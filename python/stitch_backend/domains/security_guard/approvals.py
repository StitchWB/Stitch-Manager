"""Deferred approval queue for high-risk guard decisions.

The queue deliberately stores only hashes and redacted parameter summaries.  An
approval authorizes one retry of the exact command + canonical parameter tuple
for the same caller identity; it never stores or re-exposes credential material.
"""

from __future__ import annotations

import ast
import hashlib
import json
import logging
import os
import shutil
import subprocess
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from stitch_backend.config import _app_data_dir

from .policy import Assessment, compact_params, review_params

_MAX_PENDING = 200
_MAX_APPROVED = 500
_MAX_REJECTED = 500
_MAX_HISTORY = 500
APPROVAL_TTL_SECONDS = 15 * 60
REJECTION_TTL_SECONDS = 60 * 60
_LOCK = threading.RLock()


def _state_path() -> Path:
    path = _app_data_dir() / "stitch-manager"
    path.mkdir(parents=True, exist_ok=True)
    return path / "security-guard-approvals.json"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    return value.isoformat()


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _canonical_params(params: dict[str, Any]) -> str:
    stripped = {
        key: value
        for key, value in params.items()
        if not str(key).startswith("_caller_") and key != "_guard_artifact_binding"
    }
    try:
        return json.dumps(stripped, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    except Exception:
        return repr(sorted(stripped.items()))


def _python_dependency_closure(
    script_path: Path, *, max_depth: int = 8, max_files: int = 200
) -> tuple[list[Path], bool, str | None]:
    """Static local-import closure plus completeness metadata.

    Approval digests must cover more than the entry file: mutating a helper
    module after approval is the same byte substitution attack as replacing
    the script itself.  This resolver intentionally follows only imports that
    resolve to repository/local files (source, sourceless bytecode, or native
    extension modules); stdlib/site-packages resolution is left to interpreter
    pinning and environment isolation.

    The depth/file caps are safety bounds, not permission to trust a partial
    closure.  ``complete`` is False whenever either cap prevents us from
    proving the whole local import graph; callers that bind executable bytes
    must treat that state as unbound/fail-closed.
    """
    try:
        entry = script_path.resolve()
    except OSError:
        return [], True, None
    if entry.suffix.lower() != ".py" or not entry.is_file():
        return [], True, None
    try:
        from stitch_backend.config import REPO_ROOT

        roots = [entry.parent, Path(REPO_ROOT), Path(REPO_ROOT) / "python"]
    except Exception:
        roots = [entry.parent]

    dynamic_roots: list[Path] = []

    def importable_suffixes() -> list[str]:
        """Suffixes this interpreter can load from a path entry.

        Native extensions are executable code just like ``.py`` sources.  If a
        same-directory ``helper.pyd``/``.so`` is omitted, the approved source
        tree can appear immutable while the real import loads mutable machine
        code outside the snapshot.  Bytecode-only modules are included for the
        same reason; bytecode caches below ``__pycache__`` are deliberately not
        copied, and execution uses ``-B`` so they cannot become a shadow input.
        """
        import importlib.machinery

        return list(
            dict.fromkeys(
                [
                    ".py",
                    *importlib.machinery.BYTECODE_SUFFIXES,
                    *importlib.machinery.EXTENSION_SUFFIXES,
                ]
            )
        )

    suffixes = importable_suffixes()

    def candidates(module: str, base: Path) -> list[Path]:
        parts = [part for part in module.split(".") if part]
        if not parts:
            return []
        found: list[Path] = []
        for root in [base, *dynamic_roots, *roots]:
            target = root.joinpath(*parts)
            module_candidates = [target.with_suffix(suffix) for suffix in suffixes]
            module_candidates.extend(target / f"__init__{suffix}" for suffix in suffixes)
            for candidate in module_candidates:
                found.append(candidate)
                # Importing ``a.b.c`` also executes the parent package
                # initializers for ``a`` and ``a.b``.  Those files are part of
                # the executable closure even when they are not named directly
                # in the import statement; omitting them would both change
                # snapshot semantics and hide imports performed by an initializer.
                current = candidate.parent
                while current != root and current.is_relative_to(root):
                    found.extend(current / f"__init__{suffix}" for suffix in suffixes)
                    current = current.parent
        return found

    def dynamic_dependency_reason(
        tree: ast.AST, module_path: Path
    ) -> tuple[str | None, list[Path], list[str]]:
        """Return why this module's import graph cannot be closed statically.

        Ordinary ``import`` statements have statically enumerable module names.
        ``importlib``/``__import__`` and ``exec`` do not: their operand may be
        computed at runtime and may itself depend on mutable process state.
        Likewise, mutating ``sys.path`` makes even a later lexical import
        path-dependent.  Treating those modules as fully digested would let an
        attacker alter bytes outside the approved closure, so the closure is
        deliberately marked incomplete instead of trying to guess intent.
        """
        sys_names = {"sys"}
        sys_path_names: set[str] = set()
        import_module_names: set[str] = set()
        importlib_module_names: set[str] = set()
        unsafe_importlib_import = False
        path_constructor_names: set[str] = set()
        pathlib_module_names: set[str] = set()
        os_names: set[str] = set()
        os_path_names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "sys":
                        sys_names.add(alias.asname or "sys")
                    elif alias.name == "pathlib":
                        pathlib_module_names.add(alias.asname or "pathlib")
                    elif alias.name == "os":
                        os_names.add(alias.asname or "os")
                    elif alias.name == "os.path":
                        if alias.asname:
                            os_path_names.add(alias.asname)
                        else:
                            os_names.add("os")
                    if alias.name == "importlib":
                        importlib_module_names.add(alias.asname or "importlib")
                    elif alias.name.startswith("importlib."):
                        unsafe_importlib_import = True
            elif isinstance(node, ast.ImportFrom):
                if node.module and node.module.startswith("importlib."):
                    unsafe_importlib_import = True
                if node.module == "sys":
                    for alias in node.names:
                        if alias.name == "path":
                            sys_path_names.add(alias.asname or alias.name)
                elif node.module == "importlib":
                    for alias in node.names:
                        if alias.name == "import_module":
                            import_module_names.add(alias.asname or alias.name)
                        else:
                            unsafe_importlib_import = True
                elif node.module == "pathlib":
                    for alias in node.names:
                        if alias.name == "Path":
                            path_constructor_names.add(alias.asname or alias.name)
                elif node.module == "os":
                    for alias in node.names:
                        if alias.name == "path":
                            os_path_names.add(alias.asname or alias.name)

        def is_path_constructor(expr: ast.AST) -> bool:
            if isinstance(expr, ast.Name):
                return expr.id in path_constructor_names
            return (
                isinstance(expr, ast.Attribute)
                and expr.attr == "Path"
                and isinstance(expr.value, ast.Name)
                and expr.value.id in pathlib_module_names
            )

        assignment_counts: dict[str, int] = {}
        assigned_values: dict[str, ast.AST] = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = list(node.targets) if isinstance(node, ast.Assign) else [node.target]
                value = node.value
                for target in targets:
                    if isinstance(target, ast.Name):
                        assignment_counts[target.id] = assignment_counts.get(target.id, 0) + 1
                        if value is not None:
                            assigned_values[target.id] = value
        single_assignment_values = {
            name: value
            for name, value in assigned_values.items()
            if assignment_counts.get(name) == 1
        }
        critical_binding_names = (
            sys_names
            | os_names
            | os_path_names
            | path_constructor_names
            | pathlib_module_names
        )
        if any(assignment_counts.get(name) for name in critical_binding_names):
            return "runtime module/path binding shadowing makes dependency resolution dynamic", [], []
        if any(
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and node.name in critical_binding_names
            for node in ast.walk(tree)
        ):
            return "runtime module/path binding shadowing makes dependency resolution dynamic", [], []

        def is_os_path_ref(expr: ast.AST) -> bool:
            if isinstance(expr, ast.Name):
                return expr.id in os_path_names
            return (
                isinstance(expr, ast.Attribute)
                and expr.attr == "path"
                and isinstance(expr.value, ast.Name)
                and expr.value.id in os_names
            )

        def literal_path_fragment(expr: ast.AST) -> str | None:
            if not isinstance(expr, ast.Constant) or not isinstance(expr.value, str):
                return None
            # Absolute RHS segments reset os.path.join/Path division semantics in
            # platform-specific ways.  They are rare in bootstraps; fail closed
            # rather than approximating them incorrectly.
            fragment_path = Path(expr.value)
            if fragment_path.is_absolute():
                return None
            return expr.value

        def eval_static_path(expr: ast.AST, visiting: frozenset[str] = frozenset()) -> Path | None:
            """Evaluate the tiny deterministic path DSL used by runner bootstraps.

            Supported forms are intentionally exact and literal: ``__file__``,
            single-assigned variables, ``Path(...)``, ``.parent``,
            ``.resolve()``/``.absolute()``, ``str()``, path division by literal
            segments, ``os.path.dirname/abspath`` and ``os.path.join``.  Anything
            else returns None and the surrounding sys.path mutation fails closed.
            """
            if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
                # Even an absolute literal remains a mutable original-tree path at
                # runtime.  Only ``__file__``-derived additions move together with
                # the content-addressed snapshot and can therefore be closed over
                # safely.
                return None
            if isinstance(expr, ast.Name):
                if expr.id == "__file__":
                    return module_path
                if expr.id in visiting or expr.id not in single_assignment_values:
                    return None
                return eval_static_path(
                    single_assignment_values[expr.id], visiting | {expr.id}
                )
            if isinstance(expr, ast.Attribute) and expr.attr == "parent":
                base = eval_static_path(expr.value, visiting)
                return base.parent if base is not None else None
            if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Div):
                base = eval_static_path(expr.left, visiting)
                fragment = literal_path_fragment(expr.right)
                if base is None or fragment is None:
                    return None
                return Path(os.path.normpath(str(base / fragment)))
            if not isinstance(expr, ast.Call) or expr.keywords:
                return None
            func = expr.func
            if (
                isinstance(func, ast.Name)
                and func.id == "str"
                and len(expr.args) == 1
            ):
                return eval_static_path(expr.args[0], visiting)
            if is_path_constructor(func) and len(expr.args) == 1:
                return eval_static_path(expr.args[0], visiting)
            if (
                isinstance(func, ast.Attribute)
                and func.attr in {"resolve", "absolute"}
                and not expr.args
            ):
                return eval_static_path(func.value, visiting)
            if (
                isinstance(func, ast.Attribute)
                and func.attr == "fspath"
                and isinstance(func.value, ast.Name)
                and func.value.id in os_names
                and len(expr.args) == 1
            ):
                return eval_static_path(expr.args[0], visiting)
            if (
                isinstance(func, ast.Attribute)
                and is_os_path_ref(func.value)
                and func.attr in {"dirname", "abspath"}
                and len(expr.args) == 1
            ):
                base = eval_static_path(expr.args[0], visiting)
                if base is None:
                    return None
                return base.parent if func.attr == "dirname" else base
            if (
                isinstance(func, ast.Attribute)
                and is_os_path_ref(func.value)
                and func.attr == "join"
                and len(expr.args) >= 2
            ):
                result = eval_static_path(expr.args[0], visiting)
                if result is None:
                    return None
                for segment_expr in expr.args[1:]:
                    fragment = literal_path_fragment(segment_expr)
                    if fragment is None:
                        return None
                    if fragment:
                        result = result / fragment
                return Path(os.path.normpath(str(result)))
            return None

        def deterministic_path_addition(method: str, node: ast.Call) -> Path | None:
            if node.keywords:
                return None
            if method == "append" and len(node.args) == 1:
                return eval_static_path(node.args[0])
            if method == "insert" and len(node.args) == 2:
                return eval_static_path(node.args[1])
            return None

        def is_sys_path_ref(expr: ast.AST) -> bool:
            if isinstance(expr, ast.Name) and expr.id in sys_path_names:
                return True
            if isinstance(expr, ast.Attribute) and expr.attr == "path":
                return isinstance(expr.value, ast.Name) and expr.value.id in sys_names
            if (
                isinstance(expr, ast.Call)
                and isinstance(expr.func, ast.Name)
                and expr.func.id == "getattr"
                and len(expr.args) >= 2
                and isinstance(expr.args[0], ast.Name)
                and expr.args[0].id in sys_names
                and isinstance(expr.args[1], ast.Constant)
                and expr.args[1].value == "path"
            ):
                return True
            if (
                isinstance(expr, ast.Call)
                and isinstance(expr.func, ast.Name)
                and expr.func.id == "vars"
                and len(expr.args) == 1
                and isinstance(expr.args[0], ast.Name)
                and expr.args[0].id in sys_names
            ):
                return True
            if (
                isinstance(expr, ast.Attribute)
                and expr.attr == "__dict__"
                and isinstance(expr.value, ast.Name)
                and expr.value.id in sys_names
            ):
                return True
            if isinstance(expr, ast.Subscript):
                return is_sys_path_ref(expr.value)
            return False

        # Propagate simple object aliases (``p = sys.path``) before looking for
        # mutations.  Without this, the lexical import list could be captured
        # while ``p.append(...)`` silently mutates the real search path.  A
        # bound-method alias (``f = sys.path.append``) is not statically
        # enumerable enough to reason about, so it fails closed immediately.
        changed = True
        while changed:
            changed = False
            for node in ast.walk(tree):
                if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                    continue
                targets = list(node.targets) if isinstance(node, ast.Assign) else [node.target]
                value = node.value
                if value is None:
                    continue
                if (
                    isinstance(value, ast.Attribute)
                    and is_sys_path_ref(value.value)
                    and any(isinstance(target, ast.Name) for target in targets)
                ):
                    return "runtime sys.path mutation through a bound method alias", [], []
                for target in targets:
                    if (
                        isinstance(target, ast.Name)
                        and is_sys_path_ref(value)
                        and target.id not in sys_path_names
                    ):
                        sys_path_names.add(target.id)
                        changed = True

        parent_nodes: dict[ast.AST, ast.AST] = {
            child: parent
            for parent in ast.walk(tree)
            for child in ast.iter_child_nodes(parent)
        }

        def import_module_call_kind(func: ast.AST) -> str | None:
            """Classify possible import_module calls as trusted/candidate/None."""
            if isinstance(func, ast.Name):
                if func.id in import_module_names:
                    return "trusted"
                # A same-named user function is not proof of a dynamic import,
                # but treating it as trusted would be a semantic false negative.
                if func.id == "import_module":
                    return "candidate"
                return None
            if isinstance(func, ast.Attribute) and func.attr == "import_module":
                if (
                    isinstance(func.value, ast.Name)
                    and func.value.id in importlib_module_names
                ):
                    return "trusted"
                return "candidate"
            return None

        safe_import_module_calls: set[int] = set()
        static_import_modules: list[str] = []
        unsafe_importlib = unsafe_importlib_import
        unsafe_importlib_reason = (
            "dynamic dependency import via importlib machinery" if unsafe_importlib_import else None
        )
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                call_kind = import_module_call_kind(node.func)
                if call_kind is not None:
                    if (
                        call_kind == "trusted"
                        and len(node.args) == 1
                        and isinstance(node.args[0], ast.Constant)
                        and isinstance(node.args[0].value, str)
                        and node.args[0].value
                        and not node.keywords
                    ):
                        safe_import_module_calls.add(id(node))
                        static_import_modules.append(node.args[0].value)
                    else:
                        unsafe_importlib = True
                        unsafe_importlib_reason = "dynamic dependency import via importlib.import_module()"

        def is_safe_import_module_reference(node: ast.AST) -> bool:
            parent = parent_nodes.get(node)
            return (
                isinstance(parent, ast.Call)
                and parent.func is node
                and id(parent) in safe_import_module_calls
            )

        def is_importlib_owner_reference(node: ast.AST) -> bool:
            parent = parent_nodes.get(node)
            return isinstance(parent, ast.Attribute) and parent.value is node

        if unsafe_importlib:
            return unsafe_importlib_reason or "dynamic dependency import via importlib machinery", [], []

        has_import = any(
            isinstance(node, (ast.Import, ast.ImportFrom)) for node in ast.walk(tree)
        )
        path_mutation = False
        deterministic_added_paths: list[Path] = []
        path_mutating_methods = {
            "append", "extend", "insert", "remove", "pop", "clear", "sort", "reverse"
        }
        list_mutator_names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = list(node.targets) if isinstance(node, ast.Assign) else [node.target]
                value = node.value
                if (
                    isinstance(value, ast.Attribute)
                    and value.attr in path_mutating_methods
                    and isinstance(value.value, ast.Name)
                    and value.value.id == "list"
                ):
                    list_mutator_names.update(target.id for target in targets if isinstance(target, ast.Name))
        for node in ast.walk(tree):
            # Check references as well as direct calls.  Otherwise a trivial
            # alias such as ``f = importlib.import_module; f(name)`` would
            # reintroduce an undigested dynamic dependency.  This is intentionally
            # conservative: a same-named user function also fails closed rather
            # than allowing a semantic false negative in an approval digest.
            if isinstance(node, ast.Name) and node.id in {"__import__", "exec", "eval"}:
                return f"dynamic dependency execution via {node.id}()", [], []
            if isinstance(node, ast.Attribute) and node.attr == "import_module":
                if not is_safe_import_module_reference(node):
                    return "dynamic dependency import via importlib.import_module()", [], []
            elif isinstance(node, ast.Name) and node.id in import_module_names:
                if not is_safe_import_module_reference(node):
                    return "dynamic dependency import via import_module()", [], []
            if (
                isinstance(node, ast.Name)
                and node.id in importlib_module_names
                and not is_importlib_owner_reference(node)
            ):
                return "dynamic dependency import via aliased importlib machinery", [], []
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id in importlib_module_names
                and node.attr != "import_module"
            ):
                return "dynamic dependency import via importlib machinery", [], []
            if isinstance(node, ast.Call):
                func = node.func
                if (
                    isinstance(func, ast.Name)
                    and func.id in list_mutator_names
                    and node.args
                    and is_sys_path_ref(node.args[0])
                ):
                    path_mutation = True
                elif (
                    isinstance(func, ast.Attribute)
                    and func.attr in path_mutating_methods
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "list"
                    and node.args
                    and is_sys_path_ref(node.args[0])
                ):
                    # ``list.append(sys.path, ...)`` is the same mutation as
                    # ``sys.path.append(...)``, just spelled through the type.
                    path_mutation = True
                elif (
                    isinstance(func, ast.Attribute)
                    and func.attr in path_mutating_methods
                    and is_sys_path_ref(func.value)
                ):
                    added_path = deterministic_path_addition(func.attr, node)
                    if added_path is None:
                        path_mutation = True
                    else:
                        deterministic_added_paths.append(added_path)
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                if isinstance(node, ast.Assign):
                    assignment_targets = list(node.targets)
                else:
                    assignment_targets = [node.target]
                if any(is_sys_path_ref(target) for target in assignment_targets):
                    path_mutation = True
            elif isinstance(node, ast.Delete) and any(is_sys_path_ref(target) for target in node.targets):
                path_mutation = True
        resolved_dynamic_roots: list[Path] = []
        seen_dynamic_roots: set[Path] = set()
        for dynamic_root in deterministic_added_paths:
            if dynamic_root not in seen_dynamic_roots:
                seen_dynamic_roots.add(dynamic_root)
                resolved_dynamic_roots.append(dynamic_root)
        if path_mutation and has_import:
            return "runtime sys.path mutation makes dependency resolution path-dependent", [], []
        return None, resolved_dynamic_roots, static_import_modules

    def imports_for(path: Path) -> tuple[list[Path], str | None]:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, SyntaxError, ValueError):
            return [], None
        resolved: list[Path] = []
        incomplete_reason, module_dynamic_roots, static_import_modules = dynamic_dependency_reason(tree, path)
        for dynamic_root in module_dynamic_roots:
            if dynamic_root not in dynamic_roots:
                dynamic_roots.append(dynamic_root)
        for node in ast.walk(tree):
            module_names: list[str] = []
            base = path.parent
            if isinstance(node, ast.Import):
                module_names.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = path.parent
                    for _ in range(max(node.level - 1, 0)):
                        base = base.parent
                if node.module:
                    module_names.append(node.module)
                    # ``from package import submodule`` loads both the package
                    # and the submodule.  Resolve the submodule explicitly; the
                    # imported name may also be a plain symbol, in which case the
                    # extra candidate simply does not exist.  This also covers
                    # namespace packages (directories without ``__init__.py``),
                    # where the package itself has no file to hash but the
                    # concrete submodule file does.
                    module_names.extend(
                        f"{node.module}.{alias.name}"
                        for alias in node.names
                        if alias.name != "*"
                    )
                else:
                    module_names.extend(alias.name for alias in node.names)
            for module in module_names:
                for candidate in candidates(module, base):
                    try:
                        if candidate.is_file():
                            resolved.append(candidate.resolve())
                    except OSError:
                        continue
        # Constant-string ``import_module("pkg.mod")`` calls are statically
        # enumerable too.  They are resolved against the importing module's
        # directory and deterministic bootstrap roots just like lexical imports.
        for module in static_import_modules:
            for candidate in candidates(module, path.parent):
                try:
                    if candidate.is_file():
                        resolved.append(candidate.resolve())
                except OSError:
                    continue
        return resolved, incomplete_reason

    seen = {entry}
    ordered: list[Path] = []
    queue: list[tuple[Path, int]] = [(entry, 0)]
    incomplete_reason: str | None = None
    while queue:
        current, depth = queue.pop(0)
        imports, dynamic_reason = imports_for(current)
        if dynamic_reason is not None and incomplete_reason is None:
            incomplete_reason = dynamic_reason
        if depth >= max_depth:
            if imports:
                incomplete_reason = f"dependency depth cap {max_depth} reached"
                break
            continue
        for dependency in imports:
            if dependency in seen:
                continue
            if len(ordered) >= max_files:
                incomplete_reason = f"dependency file cap {max_files} reached"
                break
            seen.add(dependency)
            ordered.append(dependency)
            queue.append((dependency, depth + 1))
        if incomplete_reason is not None:
            break
    return ordered, incomplete_reason is None, incomplete_reason


def _python_dependency_files(script_path: Path, *, max_depth: int = 6, max_files: int = 200) -> list[Path]:
    """Backward-compatible file list for the static local-import closure.

    New security-sensitive callers must use ``_python_dependency_closure`` so
    truncation cannot be mistaken for a complete dependency graph.
    """
    files, _complete, _reason = _python_dependency_closure(
        script_path, max_depth=max_depth, max_files=max_files
    )
    return files


def _artifact_digest_from_file_hashes(
    artifact_path: Path, entries: list[tuple[Path, str]]
) -> str:
    """Aggregate already measured file hashes using the artifact digest format.

    Execution snapshotting must compare the bytes it measured once, not re-read
    a mutable source file for a second digest computation.  Keeping the exact
    path-label encoding here lets snapshot code prove equivalence with the
    digest manifest that was bound at approval time.
    """
    digest = hashlib.sha256()
    base = artifact_path if artifact_path.is_dir() else artifact_path.parent
    for file_path, file_sha256 in entries:
        try:
            rel = str(file_path.relative_to(base))
        except ValueError:
            rel = str(file_path.resolve())
        digest.update(rel.encode("utf-8", errors="replace"))
        digest.update(bytes([0]))
        digest.update(bytes.fromhex(file_sha256))
    return digest.hexdigest()


def _artifact_digest(value: Any) -> str:
    """Hash a local artifact file/directory used as an approval subject.

    Binding approval to bytes prevents the classic TOCTOU bypass where a path
    is approved while benign and replaced before the approved retry executes.
    Missing or unreadable artifacts are represented explicitly so retrying
    after creation/repair cannot consume an approval granted for a different
    byte-binding state.  Files are streamed rather than size-capped: omitting
    bytes from the digest is worse than paying local disk I/O for a rare
    operator-approved action.
    """
    if not isinstance(value, str) or not value:
        return "unavailable"
    try:
        path = Path(value).expanduser()
        if not path.exists():
            return "missing"
        files = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
        if path.is_file() and path.suffix.lower() == ".py":
            dependency_files, closure_complete, closure_reason = _python_dependency_closure(path)
            if not closure_complete:
                return f"unbound:incomplete-python-dependency-closure:{closure_reason or 'truncated'}"
            files.extend(dependency_files)
        entries: list[tuple[Path, str]] = []
        for file_path in files:
            try:
                file_digest = hashlib.sha256()
                with file_path.open("rb") as handle:
                    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                        file_digest.update(chunk)
            except (OSError, ValueError):
                return "unreadable"
            entries.append((file_path, file_digest.hexdigest()))
        return _artifact_digest_from_file_hashes(path, entries)
    except (OSError, ValueError):
        return "unreadable"

def _canonical_artifact_value(key: str, value: Any, params: dict[str, Any]) -> Any:
    if not isinstance(value, str) or not value:
        return value
    if key in {"pythonBinary", "python_binary", "binaryPath", "binary_path", "executablePath", "executable_path"}:
        env = params.get("env")
        path_env = None
        if isinstance(env, dict):
            raw_path = env.get("PATH")
            path_env = str(raw_path) if raw_path is not None else ""
        return shutil.which(value, path=path_env or os.environ.get("PATH")) or value
    path = Path(value)
    if not path.is_absolute():
        try:
            from stitch_backend.config import REPO_ROOT

            return str(REPO_ROOT / path)
        except Exception:
            return value
    return value


def _looks_like_commit_sha(value: str) -> bool:
    return len(value) == 40 and all(ch in "0123456789abcdef" for ch in value.lower())


def _resolve_remote_git_ref(url: str, ref: str) -> str:
    """Resolve a mutable git ref for approval fingerprint binding.

    The resolution itself becomes part of the fingerprint: if ``main`` or a
    movable tag points somewhere else at retry time, the approved fingerprint
    no longer matches and the action remains deferred.  Lookup failure is a
    single stable state rather than an oracle about the network/error text.
    """
    if _looks_like_commit_sha(ref):
        return ref.lower()
    from urllib.parse import urlsplit

    scheme = urlsplit(url).scheme.lower()
    windows_drive = len(scheme) == 1 and len(url) >= 2 and url[1] == ":"
    scp_like_ssh = not scheme and "@" in url.split(":", 1)[0]
    if (
        not url
        or not ref
        or url.startswith("-")
        or ref.startswith("-")
        or "::" in url
        or scp_like_ssh
        or (scheme and not windows_drive and scheme not in {"https", "file"})
        or any(ch.isspace() for ch in url)
        or any(ch.isspace() for ch in ref)
    ):
        return "unresolved"
    try:
        proc = subprocess.run(
            ["git", "ls-remote", "--", url, ref],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        first = proc.stdout.splitlines()[0].split()[0] if proc.returncode == 0 and proc.stdout.splitlines() else ""
        resolved = first.lower() if _looks_like_commit_sha(first) else "unresolved"
    except (OSError, subprocess.SubprocessError, IndexError):
        resolved = "unresolved"
    return resolved


def _artifact_digests(params: dict[str, Any]) -> dict[str, str]:
    keys = {
        "path", "pluginPath", "plugin_path", "packagePath", "package_path",
        "sourcePath", "source_path", "archivePath", "archive_path",
        "artifactPath", "artifact_path", "scriptPath", "script_path", "script",
        "pythonBinary", "python_binary", "binaryPath", "binary_path",
        "executablePath", "executable_path", "filePath", "file_path",
        "configPath", "config_path", "inputFile", "input_file", "csvPath", "csv_path",
    }
    result: dict[str, str] = {}

    def walk(value: Any, prefix: str = "", depth: int = 0) -> None:
        if depth > 5:
            return
        if isinstance(value, dict):
            for key, item in value.items():
                key_s = str(key)
                label = f"{prefix}.{key_s}" if prefix else key_s
                if key_s in keys:
                    canonical = _canonical_artifact_value(key_s, item, params)
                    result[label] = _artifact_digest(canonical)
                if isinstance(item, (dict, list, tuple)):
                    walk(item, label, depth + 1)
        elif isinstance(value, (list, tuple)):
            for index, item in enumerate(value[:50]):
                if isinstance(item, (dict, list, tuple)):
                    walk(item, f"{prefix}[{index}]", depth + 1)

    walk(params)

    url = params.get("url")
    if isinstance(url, str) and url:
        ref_value = params.get("ref")
        ref = str(ref_value) if ref_value is not None else "main"
        is_release = params.get("release") is not None or (
            ref_value is None and params.get("expected_sha256") is not None
        )
        if not is_release:
            result["remoteArtifact.urlRef"] = _resolve_remote_git_ref(url, ref)
    return result


def action_fingerprint(
    command: str,
    params: dict[str, Any],
    caller_role: str | None,
    *,
    artifact_digests: dict[str, str] | None = None,
) -> str:
    material = json.dumps(
        {
            "command": command,
            "callerRole": caller_role or "guest",
            "callerUserId": params.get("_caller_user_id"),
            "params": _canonical_params(params),
            "artifactDigests": (
                _artifact_digests(params) if artifact_digests is None else artifact_digests
            ),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


@contextmanager
def _interprocess_state_lock():
    """Best-effort cross-process lock for the JSON approval state.

    The backend and stdio MCP server are separate processes.  Threading locks
    cannot serialize their read-modify-write cycles; the small sidecar lock
    file can.  Locking is intentionally blocking but covers only milliseconds
    of local JSON I/O.
    """
    lock_path = _state_path().with_suffix(".lock")
    handle = lock_path.open("a+b")
    try:
        try:
            import msvcrt

            handle.seek(0)
            msvcrt_any = cast("Any", msvcrt)
            msvcrt_any.locking(handle.fileno(), msvcrt_any.LK_LOCK, 1)
        except ImportError:
            import fcntl

            fcntl_any = cast("Any", fcntl)
            fcntl_any.flock(handle.fileno(), fcntl_any.LOCK_EX)
        yield
    finally:
        try:
            try:
                import msvcrt

                handle.seek(0)
                msvcrt_any = cast("Any", msvcrt)
                msvcrt_any.locking(handle.fileno(), msvcrt_any.LK_UNLCK, 1)
            except ImportError:
                import fcntl

                fcntl_any = cast("Any", fcntl)
                fcntl_any.flock(handle.fileno(), fcntl_any.LOCK_UN)
        finally:
            handle.close()


logger = logging.getLogger(__name__)


def _empty_state() -> dict[str, dict[str, dict[str, Any]]]:
    return {"pending": {}, "approved": {}, "rejected": {}, "history": {}}


def _read_state() -> dict[str, dict[str, dict[str, Any]]]:
    path = _state_path()
    if not path.exists():
        return _empty_state()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        # Never silently overwrite a corrupt journal on the next write:
        # quarantine it for operator recovery and start from empty state.
        quarantine = path.with_name(f"{path.name}.corrupt-{uuid.uuid4().hex[:8]}")
        try:
            path.replace(quarantine)
            logger.warning(
                "security guard approval state is corrupt; quarantined to %s",
                quarantine,
            )
        except OSError:
            logger.warning("security guard approval state is corrupt and could not be quarantined", exc_info=True)
        return _empty_state()
    state = _empty_state()
    for key in state:
        value = raw.get(key)
        if isinstance(value, dict):
            state[key] = {str(k): v for k, v in value.items() if isinstance(v, dict)}
    return state


def _write_state(state: dict[str, dict[str, dict[str, Any]]]) -> None:
    path = _state_path()
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
    tmp.replace(path)


def _prune_oldest(records: dict[str, dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    if len(records) <= limit:
        return []
    ordered = sorted(
        records,
        key=lambda key: str(
            records[key].get("createdAt")
            or records[key].get("approvedAt")
            or records[key].get("rejectedAt")
            or records[key].get("consumedAt")
            or ""
        ),
    )
    dropped: list[dict[str, Any]] = []
    for key in ordered[: len(records) - limit]:
        record = records.pop(key, None)
        if record is not None:
            dropped.append(record)
    return dropped


def _prune_audited(state: dict[str, dict[str, dict[str, Any]]], bucket: str, limit: int) -> None:
    """Prune ``bucket`` without silently dropping records.

    Pending/approved/rejected records that fall out of retention are moved to
    history with status ``dropped`` so operators can tell them apart from
    records that never existed.  History overflow is logged.
    """
    dropped = _prune_oldest(state[bucket], limit)
    if not dropped:
        return
    if bucket == "history":
        logger.warning("security guard approval history pruned %d record(s)", len(dropped))
        return
    for record in dropped:
        logger.warning(
            "security guard approval %s pruned from %s without a decision: command=%s",
            record.get("id"),
            bucket,
            record.get("command"),
        )
        item = dict(record)
        item["status"] = "dropped"
        item["droppedAt"] = _iso(_utc_now())
        history_id = str(item.get("id") or uuid.uuid4())
        state["history"][history_id] = item
    _prune_oldest(state["history"], _MAX_HISTORY)


def _expiry_iso(seconds: int) -> str:
    return _iso(_utc_now() + timedelta(seconds=seconds))


def _is_expired(record: dict[str, Any], field: str = "expiresAt") -> bool:
    expires = _parse_time(record.get(field))
    return expires is not None and expires <= _utc_now()


def _move_to_history(state: dict[str, dict[str, dict[str, Any]]], record: dict[str, Any], status: str) -> None:
    item = dict(record)
    item["status"] = status
    if status == "consumed":
        item["consumedAt"] = _iso(_utc_now())
    elif status == "expired":
        item["expiredAt"] = _iso(_utc_now())
    history_id = str(item.get("id") or uuid.uuid4())
    state["history"][history_id] = item
    _prune_oldest(state["history"], _MAX_HISTORY)


def queue_pending(
    command: str,
    params: dict[str, Any],
    caller_role: str | None,
    assessment: Assessment,
    *,
    review_extra: dict[str, Any] | None = None,
    artifact_digests: dict[str, str] | None = None,
) -> dict[str, Any]:
    fingerprint = action_fingerprint(
        command,
        params,
        caller_role,
        artifact_digests=artifact_digests,
    )
    now = _iso(_utc_now())
    with _LOCK, _interprocess_state_lock():
        state = _read_state()
        for record in state["pending"].values():
            if record.get("fingerprint") == fingerprint:
                record["attempts"] = int(record.get("attempts") or 1) + 1
                record["lastSeenAt"] = now
                _write_state(state)
                return dict(record)
        approval_id = str(uuid.uuid4())
        review_source = dict(params)
        if review_extra:
            review_source["_artifactBinding"] = review_extra
        record = {
            "id": approval_id,
            "fingerprint": fingerprint,
            "command": command,
            "callerRole": caller_role,
            "callerUserId": params.get("_caller_user_id"),
            "callerUsername": params.get("_caller_username"),
            "severity": assessment.severity.value,
            "categories": list(assessment.categories),
            "reason": assessment.reason,
            "paramsSummary": compact_params(params),
            "paramsReview": review_params(review_source),
            "createdAt": now,
            "lastSeenAt": now,
            "attempts": 1,
            "status": "pending",
        }
        state["pending"][approval_id] = record
        _prune_audited(state, "pending", _MAX_PENDING)
        _write_state(state)
        return dict(record)


def pending_rate_exceeded(caller_role: str | None, caller_user_id: Any, limit: int = 30) -> bool:
    """Return True when one caller identity is flooding the approval inbox."""
    cutoff = _utc_now() - timedelta(hours=1)
    with _LOCK, _interprocess_state_lock():
        records = list(_read_state()["pending"].values())
    count = 0
    for record in records:
        created = _parse_time(record.get("createdAt"))
        if created is None or created < cutoff:
            continue
        if record.get("callerRole") == caller_role and record.get("callerUserId") == caller_user_id:
            count += 1
    return count >= limit


def active_rejection(fingerprint: str) -> dict[str, Any] | None:
    with _LOCK, _interprocess_state_lock():
        state = _read_state()
        changed = False
        for key, record in list(state["rejected"].items()):
            if _is_expired(record, "suppressUntil"):
                state["rejected"].pop(key, None)
                _move_to_history(state, record, "expired")
                changed = True
        if changed:
            _write_state(state)
        for record in state["rejected"].values():
            if record.get("fingerprint") == fingerprint:
                return dict(record)
    return None


def consume_approved(fingerprint: str) -> bool:
    """Consume a one-shot approval for *fingerprint* if present and unexpired."""
    with _LOCK, _interprocess_state_lock():
        state = _read_state()
        changed = False
        for key, record in list(state["approved"].items()):
            if _is_expired(record):
                state["approved"].pop(key, None)
                _move_to_history(state, record, "expired")
                changed = True
        approved_record = state["approved"].pop(fingerprint, {}) or None
        if approved_record is not None:
            _move_to_history(state, approved_record, "consumed")
            changed = True
        if changed:
            _write_state(state)
        return approved_record is not None


def is_approved(fingerprint: str) -> bool:
    with _LOCK, _interprocess_state_lock():
        state = _read_state()
        record = state["approved"].get(fingerprint)
        return bool(record and not _is_expired(record))


def list_pending(limit: int = 100) -> list[dict[str, Any]]:
    with _LOCK, _interprocess_state_lock():
        records = list(_read_state()["pending"].values())
    records.sort(key=lambda item: str(item.get("createdAt", "")), reverse=True)
    return [dict(item) for item in records[: max(1, min(limit, 500))]]


def approve_pending(approval_id: str) -> dict[str, Any] | None:
    with _LOCK, _interprocess_state_lock():
        state = _read_state()
        record = state["pending"].pop(approval_id, None)
        if record is None:
            return None
        approved = dict(record)
        approved["status"] = "approved"
        approved["approvalKind"] = "once"
        approved["approvedAt"] = _iso(_utc_now())
        approved["expiresAt"] = _expiry_iso(APPROVAL_TTL_SECONDS)
        fingerprint = str(approved["fingerprint"])
        state["approved"][fingerprint] = approved
        _prune_audited(state, "approved", _MAX_APPROVED)
        _write_state(state)
        return dict(approved)


def reject_pending(approval_id: str) -> dict[str, Any] | None:
    with _LOCK, _interprocess_state_lock():
        state = _read_state()
        record = state["pending"].pop(approval_id, None)
        if record is None:
            return None
        rejected = dict(record)
        rejected["status"] = "rejected"
        rejected["rejectedAt"] = _iso(_utc_now())
        rejected["suppressUntil"] = _expiry_iso(REJECTION_TTL_SECONDS)
        state["rejected"][approval_id] = rejected
        _prune_audited(state, "rejected", _MAX_REJECTED)
        _write_state(state)
        return dict(rejected)


def continuation_status(continuation_id: str) -> dict[str, Any] | None:
    with _LOCK, _interprocess_state_lock():
        state = _read_state()
        record = state["pending"].get(continuation_id)
        if record is not None:
            return {"status": "pending", "approvalId": continuation_id, "command": record.get("command")}
        for record in state["approved"].values():
            if record.get("id") == continuation_id:
                if _is_expired(record):
                    return {"status": "expired", "approvalId": continuation_id, "command": record.get("command")}
                return {"status": "approved", "approvalId": continuation_id, "command": record.get("command"), "retryCommand": True}
        for record in state["rejected"].values():
            if record.get("id") == continuation_id:
                return {"status": "rejected", "approvalId": continuation_id, "command": record.get("command")}
        record = state["history"].get(continuation_id)
        if record is not None:
            return {"status": record.get("status", "resolved"), "approvalId": continuation_id, "command": record.get("command")}
    return None

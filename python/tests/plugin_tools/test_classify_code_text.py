from __future__ import annotations

import re
from pathlib import Path

from stitch_plugin_tools.classify import _code_text

_SIG = re.compile(r"LocalProxyServer|ProxySpec|rotate.*proxy")


def test_docstring_prose_is_not_a_signature() -> None:
    src = '"""Size-rotated access log for the host proxy."""\n\nx = 1\n'
    assert not _SIG.search(_code_text(Path("access_log.py"), src))


def test_comment_prose_is_not_a_signature() -> None:
    src = "def f():\n    # rotate the proxy log daily\n    return 1\n"
    assert not _SIG.search(_code_text(Path("m.py"), src))


def test_function_docstring_dropped() -> None:
    src = 'def f():\n    """rotate proxy notes"""\n    return 2\n'
    assert not _SIG.search(_code_text(Path("m.py"), src))


def test_code_identifiers_still_match() -> None:
    src = '"""harmless"""\nfrom x import LocalProxyServer\n'
    assert _SIG.search(_code_text(Path("m.py"), src))


def test_string_literal_in_code_still_matches() -> None:
    src = 'MODE = "rotate_proxy_pool"\n'
    assert _SIG.search(_code_text(Path("m.py"), src))


def test_non_python_scanned_raw() -> None:
    src = "rotate every proxy"
    assert _code_text(Path("notes.md"), src) == src


def test_untokenizable_python_scanned_raw() -> None:
    src = 'x = """unterminated rotate proxy\n'
    assert _SIG.search(_code_text(Path("m.py"), src))

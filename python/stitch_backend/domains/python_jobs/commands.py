"""Python Jobs command handlers — 5 commands.

Generic subprocess job management: start, cancel, status, control, run.
"""

from __future__ import annotations

import asyncio
import sys

from stitch_backend.core.command_registry import register_command
from stitch_backend.domains.security_guard.artifact_binding import (
    ArtifactBindingError,
    verify_approved_artifact,
)
from stitch_backend.domains.security_guard.execution_snapshots import (
    ExecutionSnapshotError,
    prepare_python_execution_snapshot,
)
from stitch_backend.domains.security_guard.redaction import scrub_secret_text


@register_command("start_python_job", admin_only=True, risk_categories=("execution",), approval_class="once")
async def cmd_start_python_job(params: dict) -> dict:
    """Start a Python subprocess job."""
    from stitch_backend.config import REPO_ROOT
    from stitch_backend.domains.python_jobs.service import get_job_manager

    req = params.get("request", params)
    script = req.get("scriptPath", "")
    if not script:
        return {"error": "scriptPath is required"}

    # Resolve relative paths against REPO_ROOT so 'python/foo.py' works
    # regardless of the backend process cwd.
    from pathlib import Path
    script_path = Path(script)
    if not script_path.is_absolute():
        script = str(REPO_ROOT / script)

    from stitch_backend.domains.python_jobs.sandbox import (
        validate_python_binary,
        validate_python_script,
    )

    try:
        script = validate_python_script(script)
        validated_python_binary = validate_python_binary(
            req.get("pythonBinary") or sys.executable
        )
    except ValueError as exc:
        return {"error": str(exc)}

    try:
        # Measure the complete local import closure once, prove that those
        # measured bytes match the consumed approval, then execute only the
        # content-addressed immutable copy.  The mutable caller-supplied path
        # is never passed to the interpreter.
        snapshot = prepare_python_execution_snapshot(
            params, "start_python_job", "scriptPath", script
        )
        if req.get("pythonBinary"):
            verify_approved_artifact(
                params, "start_python_job", "pythonBinary", validated_python_binary
            )
    except (ArtifactBindingError, ExecutionSnapshotError) as exc:
        return {"error": str(exc), "reason": "artifact_binding_mismatch"}

    job = await get_job_manager().start(
        script_path=str(snapshot.entry_path),
        args=req.get("args"),
        env=req.get("env"),
        cwd=req.get("cwd"),
        timeout_ms=req.get("timeoutMs", 300_000),
        correlation_id=req.get("correlationId"),
        python_binary=validated_python_binary,
    )
    return {"jobId": job.id}


@register_command("cancel_python_job", admin_only=True, risk_categories=("execution", "control_plane_mutation"), approval_class="once")
async def cmd_cancel_python_job(params: dict) -> bool:
    """Cancel a running Python job."""
    from stitch_backend.domains.python_jobs.service import get_job_manager

    job_id = params.get("jobId", "")
    return await get_job_manager().cancel(job_id)


@register_command("get_python_job_status")
async def cmd_get_python_job_status(params: dict) -> dict | None:
    """Get status of a Python job."""
    from stitch_backend.domains.python_jobs.service import get_job_manager

    job_id = params.get("jobId", "")
    job = get_job_manager().get_status(job_id)
    if not job:
        return None
    return {
        "jobId": job.id,
        "state": job.state,
        "startedAt": job.started_at,
        "finishedAt": job.finished_at,
        "exitCode": job.exit_code,
        "error": job.error,
        "correlationId": job.correlation_id,
        "resultPayload": job.result_payload,
    }


@register_command("send_python_job_control", admin_only=True, risk_categories=("execution", "control_plane_mutation"), approval_class="once")
async def cmd_send_python_job_control(params: dict) -> bool:
    """Send a control command to a running Python job."""
    from stitch_backend.domains.python_jobs.service import get_job_manager

    req = params.get("request", params)
    job_id = req.get("jobId", "")
    command = req.get("command", "")
    payload = req.get("payload")
    return get_job_manager().send_control(job_id, command, payload)


@register_command("run_python_script", admin_only=True, risk_categories=("execution",), approval_class="once")
async def cmd_run_python_script(params: dict) -> str:
    """Run a Python script and return stdout as str."""
    script = params.get("scriptPath", params.get("script", ""))
    if not script:
        return "error: scriptPath is required"

    python_binary = params.get("pythonBinary") or sys.executable
    args = params.get("args") or []
    timeout_secs = params.get("timeoutMs", 120_000) / 1000.0

    from stitch_backend.domains.python_jobs.sandbox import (
        sanitized_subprocess_env,
        validate_python_binary,
        validate_python_script,
    )

    try:
        python_binary = validate_python_binary(python_binary)
        script = validate_python_script(script)
    except ValueError as exc:
        return f"error: {exc}"

    try:
        script_key = "scriptPath" if "scriptPath" in params else "script"
        snapshot = prepare_python_execution_snapshot(
            params, "run_python_script", script_key, script
        )
        if params.get("pythonBinary"):
            verify_approved_artifact(
                params, "run_python_script", "pythonBinary", python_binary
            )
    except (ArtifactBindingError, ExecutionSnapshotError) as exc:
        return f"error: {exc}"

    env = sanitized_subprocess_env(params.get("env"))
    cmd = [python_binary, "-B", str(snapshot.entry_path)] + args
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=params.get("cwd"),
            env=env,
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=timeout_secs
        )
        if proc.returncode != 0:
            return scrub_secret_text(stderr.decode("utf-8", errors="replace")[:2000])
        return scrub_secret_text(stdout.decode("utf-8", errors="replace"))
    except TimeoutError:
        if 'proc' in locals() and proc.returncode is None:
            proc.kill()
            try:
                await asyncio.wait_for(proc.wait(), timeout=5)
            except TimeoutError:
                pass
        return f"error: script timed out after {timeout_secs:.0f}s"
    except FileNotFoundError:
        return f"error: Python binary not found: {python_binary}"
    except Exception as e:
        return f"error: {scrub_secret_text(str(e))}"


@register_command("start_composed_flow_job", admin_only=True, risk_categories=("execution",), approval_class="once")
async def cmd_start_composed_flow_job(params: dict) -> dict:
    """Start a composed flow execution as a Python job."""
    from stitch_backend.config import REPO_ROOT
    from stitch_backend.domains.python_jobs.service import get_job_manager

    req = params.get("request", params)
    alias = req.get("alias", "")
    plan_json = req.get("planJson", req.get("plan_json", ""))
    headless = req.get("headless", False)
    persist = req.get("persistAccounts", True)

    args = ["--alias", alias, "--plan", plan_json]
    if headless:
        args.append("--headless")
    if persist:
        args.append("--persist")

    script_path = str(REPO_ROOT / "python" / "run_composed_flow.py")
    job = await get_job_manager().start(
        script_path=script_path,
        args=args,
        timeout_ms=req.get("timeoutMs", 300_000),
        correlation_id=req.get("correlationId"),
    )
    return {"jobId": job.id}

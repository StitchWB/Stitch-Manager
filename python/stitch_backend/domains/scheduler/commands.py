"""Scheduler command handlers.

Exposes scheduled task CRUD, execution, and scheduler service control
to the frontend via the command registry.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

import logging
from typing import Any, cast

from stitch_backend.core.command_decorator import command
from stitch_backend.core.command_registry import register_command
from stitch_backend.core.event_bus import event_bus
from stitch_backend.database import run_in_session
from stitch_backend.domains.scheduler.service import (
    Schedule,
    TaskType,
    _calculate_next_run,
    create_task,
    create_template,
    delete_task,
    delete_template,
    execution_to_dict,
    finalize_script_snapshot,
    get_executions,
    get_task_by_id,
    get_tasks,
    get_templates,
    pin_script_digest,
    task_to_dict,
    template_to_dict,
    update_task,
    update_template,
)
from stitch_backend.domains.scheduler.worker import execute_task_now, get_worker
from stitch_backend.domains.security_guard.artifact_binding import (
    ArtifactBindingError,
    verify_approved_python_dependency_manifest,
)

logger = logging.getLogger(__name__)


def _parse_schedule(d: dict[str, Any] | Any) -> Schedule:
    """Build a Schedule from a frontend dict."""
    if isinstance(d, Schedule):
        return d
    if not isinstance(d, dict):
        return Schedule(type="once", timestamp=int(d) if d else None)
    return Schedule(
        type=d.get("type", "once"),
        timestamp=d.get("timestamp"),
        seconds=d.get("seconds"),
        hour=d.get("hour"),
        minute=d.get("minute"),
        task_id=d.get("taskId"),
        delay_seconds=d.get("delaySeconds"),
    )


_TASK_TYPE_UNION_KEYS = (
    "registerProvider",
    "loginAccount",
    "refreshToken",
    "customScript",
)


def _parse_task_type(d: dict[str, Any] | Any) -> TaskType:
    """Build a TaskType from a frontend dict.

    Accepts both wire shapes: the flat form (``{"type", "provider",
    "accountId", "scriptPath"}`` — what the backend serializes) and the
    Rust-era tagged union (``{"registerProvider": {"provider": ...}}``
    et al, with nested ``provider`` / ``account_id`` / ``script_path``).
    """
    if isinstance(d, TaskType):
        return d
    if not isinstance(d, dict):
        return TaskType(type="customScript")
    for key in _TASK_TYPE_UNION_KEYS:
        nested = d.get(key)
        if isinstance(nested, dict):
            return TaskType(
                type=key,
                provider=nested.get("provider"),
                account_id=nested.get("accountId", nested.get("account_id")),
                script_path=nested.get("scriptPath", nested.get("script_path")),
            )
    return TaskType(
        type=d.get("type", "customScript"),
        provider=d.get("provider"),
        account_id=d.get("accountId"),
        script_path=d.get("scriptPath"),
    )


def _script_param_key(raw_task_type: Any) -> str:
    """Return the spelling used by the original tagged/flat taskType payload."""
    if isinstance(raw_task_type, dict):
        if "script_path" in raw_task_type:
            return "script_path"
        for key in _TASK_TYPE_UNION_KEYS:
            nested = raw_task_type.get(key)
            if isinstance(nested, dict) and "script_path" in nested:
                return "script_path"
    return "scriptPath"


def _verify_script_binding_before_pinning(
    params: dict[str, Any], command_name: str, raw_task_type: Any, task_type: TaskType
) -> None:
    """Verify the already measured manifest before canonizing it as a snapshot.

    ``pin_script_digest`` measures hashes first and does not copy bytes when
    invoked by these guarded handlers.  This check compares that exact
    measurement with the consumed approval; only then may the measured closure
    be copied into the immutable execution snapshot and stored in the task row.
    """
    if task_type.type != "customScript" or not task_type.script_path:
        return
    verify_approved_python_dependency_manifest(
        params,
        command_name,
        _script_param_key(raw_task_type),
        task_type.script_path,
        task_type.script_dependencies,
    )


def _finalize_verified_script_snapshot(raw_task_type: Any, task_type: TaskType) -> None:
    """Copy only after approval verification; copy verification still uses measured hashes."""
    if task_type.type != "customScript" or not task_type.script_path:
        return
    if not finalize_script_snapshot(task_type):
        raise ArtifactBindingError(
            f"{_script_param_key(raw_task_type)} dependency closure could not be pinned "
            "completely; refusing to execute"
        )


# ── Task CRUD ─────────────────────────────────────────────────────────────────


@command("get_scheduled_tasks", readonly=True)
async def cmd_get_tasks(db: AsyncSession, params: dict) -> list[dict]:
    """Get all scheduled tasks."""

    tasks = await get_tasks(db)
    return [task_to_dict(t) for t in tasks]


@register_command("create_scheduled_task", admin_only=True, risk_categories=("execution",), approval_class="once")
async def cmd_create_task(params: dict) -> int:
    """Create a new scheduled task."""
    name = str(params.get("name", ""))
    raw_task_type = params.get("taskType", params.get("task_type", {}))
    task_type = _parse_task_type(raw_task_type)
    schedule = _parse_schedule(params.get("schedule", {}))
    config = str(params.get("config", "{}"))

    async def _op(db):
        if task_type.type == "customScript" and task_type.script_path:
            # Measure first, then prove the measured files still match the
            # approved closure.  create_task must not re-read and silently re-pin
            # different bytes after this check.
            pin_script_digest(task_type, create_snapshot=False)
            _verify_script_binding_before_pinning(
                params, "create_scheduled_task", raw_task_type, task_type
            )
            _finalize_verified_script_snapshot(raw_task_type, task_type)
            return await create_task(
                db, name, task_type, schedule, config, pin_script=False
            )
        return await create_task(db, name, task_type, schedule, config)
    task_id = cast("int", await run_in_session(_op))
    try:
        await event_bus.emit("scheduler.tasks_changed", {"task_id": task_id})
    except Exception:
        logger.debug("[scheduler] failed to emit tasks_changed", exc_info=True)
    return task_id


@register_command("update_scheduled_task", admin_only=True, risk_categories=("execution",), approval_class="once")
async def cmd_update_task(params: dict) -> dict:
    """Update an existing scheduled task."""
    task_data = params.get("task", params)
    task_id = int(task_data.get("id", 0))

    async def _op(db):
        existing = await get_task_by_id(db, task_id)
        if not existing:
            raise ValueError(f"Task {task_id} not found")

        existing.name = task_data.get("name", existing.name)
        existing.enabled = bool(task_data.get("enabled", existing.enabled))
        if "taskType" in task_data or "task_type" in task_data:
            raw_task_type = task_data.get("taskType", task_data.get("task_type"))
            existing.task_type = _parse_task_type(raw_task_type)
            # Re-bind the artifact digest whenever the taskType is replaced.
            # Crucially this is NOT done on toggle/config-only updates:
            # recomputing there would rebind approval to attacker-swapped bytes.
            # Measure first and then verify the measured closure so a concurrent
            # replacement cannot be canonized into the stored digest manifest.
            pin_script_digest(existing.task_type, create_snapshot=False)
            _verify_script_binding_before_pinning(
                params, "update_scheduled_task", raw_task_type, existing.task_type
            )
            _finalize_verified_script_snapshot(raw_task_type, existing.task_type)
        if "schedule" in task_data:
            existing.schedule = _parse_schedule(task_data["schedule"])
            existing.next_run = _calculate_next_run(existing.schedule)
        if "config" in task_data:
            existing.config = str(task_data["config"])

        await update_task(db, existing)
        return task_to_dict(existing)

    result = cast("dict", await run_in_session(_op))
    try:
        await event_bus.emit("scheduler.tasks_changed", {"task_id": task_id})
    except Exception:
        logger.debug("[scheduler] failed to emit tasks_changed", exc_info=True)
    return result

@register_command("delete_scheduled_task", admin_only=True)
async def cmd_delete_task(params: dict) -> dict:
    """Delete a scheduled task."""
    task_id = int(params.get("taskId", params.get("task_id", 0)))

    async def _op(db):
        await delete_task(db, task_id)
        return {"deleted": task_id}
    result = cast("dict", await run_in_session(_op))
    try:
        await event_bus.emit("scheduler.tasks_changed", {"task_id": task_id})
    except Exception:
        logger.debug("[scheduler] failed to emit tasks_changed", exc_info=True)
    return result


@register_command("toggle_scheduled_task", admin_only=True, risk_categories=("execution",), approval_class="once")
async def cmd_toggle_task(params: dict) -> dict:
    """Toggle a task's enabled state."""
    task_id = int(params.get("taskId", params.get("task_id", 0)))
    enabled = bool(params.get("enabled", True))

    async def _op(db):
        task = await get_task_by_id(db, task_id)
        if not task:
            raise ValueError(f"Task {task_id} not found")
        task.enabled = enabled
        await update_task(db, task)
        return task_to_dict(task)
    result = cast("dict", await run_in_session(_op))
    try:
        await event_bus.emit("scheduler.tasks_changed", {"task_id": task_id})
    except Exception:
        logger.debug("[scheduler] failed to emit tasks_changed", exc_info=True)
    return result


# ── Execution ─────────────────────────────────────────────────────────────────


@register_command("execute_task_now", timeout=-1, admin_only=True, risk_categories=("execution",), approval_class="once")
async def cmd_execute_now(params: dict) -> str:
    """Execute a task immediately.

    The task itself runs OUTSIDE the lookup session: ``execute_task_now``
    opens its own write session, and nesting it inside another write session
    would deadlock on the size-1 write pool.
    """
    task_id = int(params.get("taskId", params.get("task_id", 0)))

    async def _op(db):
        task = await get_task_by_id(db, task_id)
        if not task:
            raise ValueError(f"Task {task_id} not found")
        return task

    task = await run_in_session(_op)
    result = await execute_task_now(task)
    try:
        await event_bus.emit("scheduler.tasks_changed", {"task_id": task_id})
    except Exception:
        logger.debug("[scheduler] failed to emit tasks_changed", exc_info=True)
    return result


@command("get_task_executions", readonly=True)
async def cmd_get_executions(db: AsyncSession, params: dict) -> list[dict]:
    """Get execution history for a task."""
    task_id = int(params.get("taskId", params.get("task_id", 0)))
    limit = int(params.get("limit", 50))

    execs = await get_executions(db, task_id, limit)
    return [execution_to_dict(e) for e in execs]


# ── Scheduler service control ─────────────────────────────────────────────────


@register_command("start_scheduler", admin_only=True, risk_categories=("execution",), approval_class="once")
async def cmd_start_scheduler(params: dict) -> dict:
    """Start the scheduler worker."""
    worker = get_worker()
    await worker.start()
    return {"running": True}


@register_command("stop_scheduler", admin_only=True)
async def cmd_stop_scheduler(params: dict) -> dict:
    """Stop the scheduler worker."""
    worker = get_worker()
    await worker.stop()
    return {"running": False}


@register_command("get_scheduler_status", readonly=True)
async def cmd_scheduler_status(params: dict) -> bool:
    """Check if the scheduler is running."""
    return get_worker().is_running


# ── Templates ─────────────────────────────────────────────────────────────────


@command("get_scheduler_templates", readonly=True)
async def cmd_get_templates(db: AsyncSession, params: dict) -> list[dict]:
    """Get all scheduler templates."""

    templates = await get_templates(db)
    return [template_to_dict(t) for t in templates]


@command("create_scheduler_template", admin_only=True, risk_categories=("execution", "control_plane_mutation"), approval_class="once")
async def cmd_create_template(db: AsyncSession, params: dict) -> int:
    """Create a new scheduler template."""
    name = str(params.get("name", ""))
    description = params.get("description")
    task_type = _parse_task_type(params.get("taskType", params.get("task_type", {})))
    schedule = _parse_schedule(params.get("schedule", {}))
    config = str(params.get("config", "{}"))

    return await create_template(db, name, description, task_type, schedule, config)


@command("update_scheduler_template", admin_only=True, risk_categories=("execution", "control_plane_mutation"), approval_class="once")
async def cmd_update_template(db: AsyncSession, params: dict) -> dict:
    """Update an existing scheduler template."""
    tmpl_data = params.get("template", params)

    tmpl_id = int(tmpl_data.get("id", 0))
    templates = await get_templates(db)
    existing = next((t for t in templates if t.id == tmpl_id), None)
    if not existing:
        raise ValueError(f"Template {tmpl_id} not found")

    existing.name = tmpl_data.get("name", existing.name)
    existing.description = tmpl_data.get("description", existing.description)
    if "taskType" in tmpl_data or "task_type" in tmpl_data:
        existing.task_type = _parse_task_type(tmpl_data.get("taskType", tmpl_data.get("task_type")))
    if "schedule" in tmpl_data:
        existing.schedule = _parse_schedule(tmpl_data["schedule"])
    if "config" in tmpl_data:
        existing.config = str(tmpl_data["config"])

    await update_template(db, existing)
    return template_to_dict(existing)


@command("delete_scheduler_template", admin_only=True, risk_categories=("control_plane_mutation",), approval_class="once")
async def cmd_delete_template(db: AsyncSession, params: dict) -> dict:
    """Delete a scheduler template."""
    template_id = int(params.get("templateId", params.get("template_id", 0)))

    await delete_template(db, template_id)
    return {"deleted": template_id}


@register_command("create_scheduled_task_from_template", admin_only=True, risk_categories=("execution",), approval_class="once")
async def cmd_create_from_template(params: dict) -> int:
    """Create a scheduled task from a template."""
    template_id = int(params.get("templateId", params.get("template_id", 0)))
    name_override = params.get("nameOverride")

    async def _op(db):
        templates = await get_templates(db)
        tmpl = next((t for t in templates if t.id == template_id), None)
        if not tmpl:
            raise ValueError(f"Template {template_id} not found")

        name = (name_override or "").strip() or tmpl.name
        return await create_task(db, name, tmpl.task_type, tmpl.schedule, tmpl.config)

    task_id = cast("int", await run_in_session(_op))
    try:
        await event_bus.emit("scheduler.tasks_changed", {"task_id": task_id})
    except Exception:
        logger.debug("[scheduler] failed to emit tasks_changed", exc_info=True)
    return task_id

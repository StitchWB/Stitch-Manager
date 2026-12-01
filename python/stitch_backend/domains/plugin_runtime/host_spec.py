"""SidecarSpec construction for a plugin host's child process."""

from __future__ import annotations

from typing import TYPE_CHECKING

from stitch_backend.domains.sidecar import LaunchPlan, SidecarSpec

if TYPE_CHECKING:
    from pathlib import Path

    from stitch_backend.domains.plugin_runtime.host import ServicePluginHost


def _verify_signed_package_before_spawn(package_dir: Path) -> None:
    """Re-verify a signed package immediately before every child spawn.

    Discovery-time verification is not a durable execution boundary: package
    bytes can be replaced after the backend has started, and host restart,
    reload, and LKG rollback paths all spawn new interpreters later.  The
    supervisor invokes this through ``prepare`` on each spawn attempt, including
    crash restarts, so a signed package that no longer verifies never executes.
    """
    from autoreg.plugin import crypto

    signature = crypto.read_signature(package_dir)
    pubkey = crypto.load_embedded_pubkey()
    if not signature:
        raise ValueError(f"signed service plugin package is unsigned: {package_dir}")
    if not pubkey:
        raise ValueError("no embedded plugin public key; refusing signed plugin execution")
    if not crypto.verify_package(package_dir, signature, pubkey):
        raise ValueError(f"service plugin signature verification failed: {package_dir}")


def make_spec(host: ServicePluginHost) -> SidecarSpec:
    def prepare(_settings: dict | None) -> LaunchPlan:
        if host.requires_signature and host.package_dir is not None:
            _verify_signed_package_before_spawn(host.package_dir)
        return LaunchPlan(
            command=list(host._command),
            cwd=host._cwd,
            env=dict(host._env),
            stdio="pipes",
            config={"plugin_id": host.plugin_id},
            host_driver=host.host_driver,
        )

    def on_stop() -> None:
        host._stopping = True
        if host._monitor_task and not host._monitor_task.done():
            host._monitor_task.cancel()
        try:
            host.rpc._finalize()
        except Exception:  # noqa: BLE001
            pass

    return SidecarSpec(
        name=host.sidecar_name,
        display_name=f"Plugin: {host.plugin_id}",
        prepare=prepare,
        on_stop=on_stop,
    )

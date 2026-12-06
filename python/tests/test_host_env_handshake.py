"""host_env: real user locations handed to host_driver plugins in plugin.init."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

import pytest

from autoreg.plugin.childenv import HOST_ENV, host_env_snapshot
from autoreg.plugin.rpc import RpcPluginClient
from stitch_backend.domains.plugin_runtime import host_attach
from stitch_backend.domains.plugin_runtime.host import ServicePluginHost
from stitch_backend.domains.plugin_runtime.host_capabilities import SUPPORTED_CAPABILITIES


def test_snapshot_reports_real_locations(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", os.pathsep.join(["C:/tools/git", "C:/tools/node"]))
    snap = host_env_snapshot()
    assert snap["home"] == str(Path.home())
    assert snap["temp"] == tempfile.gettempdir()
    assert snap["path"].endswith("node")
    assert set(snap) == {"home", "temp", "path"}


def test_host_advertises_host_env() -> None:
    assert HOST_ENV in SUPPORTED_CAPABILITIES


def _captured_init(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, host_driver: bool) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def fake_attach(self: RpcPluginClient, proc: Any, *, init_params: dict[str, Any], **_: Any) -> None:
        captured.update(init_params)
        self._init_result = {}

    monkeypatch.setattr(RpcPluginClient, "attach", fake_attach)
    monkeypatch.setattr(host_attach, "register_engine_handlers", lambda rpc: None)
    monkeypatch.setattr(host_attach, "register_secret_handlers", lambda rpc, pid: None)
    host = ServicePluginHost(
        plugin_id="env-probe", command=["x"], host_driver=host_driver, data_dir=tmp_path / "data"
    )
    monkeypatch.setattr(host, "_register_plugin_rpc_handler", lambda: None)
    monkeypatch.setattr(host, "_apply_memory_caps_best_effort", lambda proc: None)

    class _Proc:
        stderr = None

    host_attach.attach_rpc(host, _Proc(), timeout=1.0)  # type: ignore[arg-type]
    return captured


def test_host_driver_init_carries_host_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    params = _captured_init(monkeypatch, tmp_path, host_driver=True)
    assert params[HOST_ENV]["home"] == str(Path.home())


def test_plain_plugin_never_sees_host_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    params = _captured_init(monkeypatch, tmp_path, host_driver=False)
    assert HOST_ENV not in params

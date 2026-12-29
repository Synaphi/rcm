from __future__ import annotations
import _path  # noqa: F401
import inspect
import json
import os
import re
from pathlib import Path
import tempfile
import ray_monitor as rm

SRC = Path(__file__).resolve().parent.parent / "src"


def test_tray_and_quit_have_no_ray_actions():
    tray = inspect.getsource(rm.RayApp._build_tray)
    for label in ("Start Head", "Connect Worker", '"Stop"', '"Reset"', '"Dashboard"', "stop_ray"):
        assert label not in tray, label
    for label in ('"Show"', '"Process Cleanup"', '"Logs"', '"Quit"'):
        assert label in tray, label
    params = list(inspect.signature(rm.RayApp._quit).parameters)
    assert params == ["self", "source"]
    quit_src = inspect.getsource(rm.RayApp._quit)
    assert "stop_for_quit" not in quit_src
    assert "time.sleep(8.0)" in quit_src


def test_main_window_has_no_ray_controls():
    ui = inspect.getsource(rm.RayApp._build_ui)
    for text in ('"Join"', '"Start"', '"Stop"', '"Restart"', '"Reset"', '"Repair"', '"Dashboard"', '"Ray:"'):
        assert text not in ui, text
    for text in (
        '" Fleet "',
        '"PCs:"',
        '"Settings..."',
        '"Cleanup..."',
        '"Fit Screen"',
        '"Logs..."',
    ):
        assert text in ui, text


def test_fresh_config_names_no_pc():
    original = rm.CONFIG_PATH
    try:
        with tempfile.TemporaryDirectory() as tmp:
            rm.CONFIG_PATH = str(Path(tmp) / "config.json")
            cfg = rm.load_config()
            assert cfg["schema_version"] == rm.DEFAULT_CONFIG["schema_version"]
            assert cfg["autostart_login"] is True
            assert cfg["this"] == {"ip": "auto"}
            assert cfg["tailscale_os_filter"] == ["windows", "linux"]
            assert cfg["node_overrides"] == {}
            assert cfg["controller_ips"] == []
    finally:
        rm.CONFIG_PATH = original


def test_config_read_failures_never_lose_names():
    original = rm.CONFIG_PATH
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            rm.CONFIG_PATH = str(path)
            path.write_text(
                json.dumps({"nodes": [{"name": "Box", "ip": "100.5.5.5", "rdp_user": "BOX\\u"}]}),
                encoding="utf-8",
            )
            cfg = rm.load_config()
            assert cfg["node_overrides"]["100.5.5.5"] == {"name": "Box", "rdp_user": "BOX\\u"}
            path.write_text("[1, 2]", encoding="utf-8")
            rm.load_config()
            assert Path(str(path) + ".bak").read_text(encoding="utf-8") == "[1, 2]"
            path.write_text(json.dumps({"schema_version": 16, "poll_interval": 2.5}), encoding="utf-8")
            real_open = open

            def deny(p, *a, **k):
                if str(p) == str(path) and "r" in (a[0] if a else k.get("mode", "r")):
                    raise PermissionError("locked")
                return real_open(p, *a, **k)

            import builtins

            builtins.open = deny
            try:
                cfg = rm.load_config()
            finally:
                builtins.open = real_open
            assert cfg["poll_interval"] == 1.5
            assert json.loads(path.read_text(encoding="utf-8"))["poll_interval"] == 2.5
    finally:
        rm.CONFIG_PATH = original


def test_autostart_prefers_task_and_falls_back_to_run_value():
    script = rm.autostart_task_script(True, "C:\\Rt\\it's\\RayClusterManager.exe")
    assert "-RunLevel Highest" in script and "-AtLogOn" in script
    assert "-ExecutionTimeLimit ([TimeSpan]::Zero)" in script
    assert "-AllowStartIfOnBatteries" in script
    assert "it''s" in script
    assert "-Argument" not in script
    assert "Unregister-ScheduledTask" in rm.autostart_task_script(False)
    calls = []
    ok = rm.set_login_autostart(True, runner=lambda s: (0, ""), run_value=lambda v: calls.append(v))
    assert "Task Scheduler" in ok and calls == [None]
    calls.clear()
    fallback = rm.set_login_autostart(
        True, runner=lambda s: (1, "Access is denied"), run_value=lambda v: calls.append(v)
    )
    assert "fell back" in fallback and calls and calls[0]
    calls.clear()
    off = rm.set_login_autostart(False, runner=lambda s: (0, ""), run_value=lambda v: calls.append(v))
    assert off.startswith("off") and calls == [None]


def test_schema16_turns_sign_in_start_on_once():
    original = rm.CONFIG_PATH
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            rm.CONFIG_PATH = str(path)
            path.write_text(json.dumps({"schema_version": 16, "autostart_login": False}), encoding="utf-8")
            assert rm.load_config()["autostart_login"] is True
            saved = json.loads(path.read_text(encoding="utf-8"))
            saved["autostart_login"] = False
            path.write_text(json.dumps(saved), encoding="utf-8")
            assert rm.load_config()["autostart_login"] is False
    finally:
        rm.CONFIG_PATH = original


def test_save_strips_runtime_tailnet():
    original = rm.CONFIG_PATH
    try:
        with tempfile.TemporaryDirectory() as tmp:
            rm.CONFIG_PATH = str(Path(tmp) / "config.json")
            cfg = rm.load_config()
            cfg["_runtime_tailnet"] = [{"ip": "100.1.1.1"}]
            cfg["_runtime_tailnet_error"] = "x"
            rm.save_config(cfg)
            saved = json.loads(Path(rm.CONFIG_PATH).read_text(encoding="utf-8"))
            assert "_runtime_tailnet" not in saved
            assert "_runtime_tailnet_error" not in saved
    finally:
        rm.CONFIG_PATH = original


def test_no_ray_leftovers_in_sources():
    for name in ("ray_monitor.py", "temps_server.py", "process_cleanup.py"):
        text = (SRC / name).read_text(encoding="utf-8")
        assert re.search("(?<![a-z])ray\\.exe", text) is None, name
        for needle in (
            "ray start",
            "raylet",
            "gcs_server",
            "6379",
            "8265",
            "/cluster-config",
            "cluster.json",
            "RayController",
            "WorkerWatchdog",
            "HeadDashboardGuard",
            "ClusterReconfigurator",
            "is_controller_node",
        ):
            assert needle not in text, (name, needle)
    assert "tailscale_nodes.TailscaleInventory" in (SRC / "ray_monitor.py").read_text(encoding="utf-8")


def test_resolve_local_ip_prefers_setting_then_tailnet_self():
    assert rm.resolve_local_ip({"this": {"ip": "100.9.9.9"}}) == "100.9.9.9"
    cfg = {
        "this": {"ip": "auto"},
        "_runtime_tailnet": [{"ip": "100.2.2.2"}, {"ip": "100.3.3.3", "is_self": True}],
    }
    assert rm.resolve_local_ip(cfg) == "100.3.3.3"
    cached = {"this": {"ip": "auto"}, "tailscale_cache": [{"ip": "100.4.4.4", "is_self": True}]}
    assert rm.resolve_local_ip(cached) == "100.4.4.4"


class _List:
    """Just enough of a Listbox for _render_nodes."""

    def __init__(self, selected):
        self.rows, self.selected = [], selected

    def curselection(self):
        return (self.selected,)

    def delete(self, *_):
        self.rows, self.selected = [], None

    def insert(self, _where, line):
        self.rows.append(line)

    def size(self):
        return len(self.rows)

    def itemconfigure(self, *_, **__):
        pass

    def selection_set(self, index):
        self.selected = index


def test_selection_stays_on_the_same_pc_when_the_order_changes():
    a, b = (rm.NodeView(ip=f"100.64.0.{i}", hostname=f"PC-{i}", alive=True) for i in (1, 2))
    app = object.__new__(rm.RayApp)
    app.__dict__.update(
        _node_cols={}, cfg=dict(rm.DEFAULT_CONFIG), nodes_list=_List(1), _displayed_nodes=[a, b]
    )
    app.__dict__["nodes_header"] = type("H", (), {"configure": lambda self, **_: None})()
    app._update_rdp_button = lambda: None
    app._render_nodes([b, a])
    assert app.nodes_list.selected == 0
    app._render_nodes([a])
    assert app.nodes_list.selected is None


def test_bad_values_are_not_numbers():
    assert [rm._num_or_none(v) for v in ("nan", "inf", 10**400, None, "x", "1.5")] == [None] * 5 + [1.5]


def main():
    tests = [
        test_selection_stays_on_the_same_pc_when_the_order_changes,
        test_bad_values_are_not_numbers,
        test_tray_and_quit_have_no_ray_actions,
        test_main_window_has_no_ray_controls,
        test_fresh_config_names_no_pc,
        test_config_read_failures_never_lose_names,
        test_autostart_prefers_task_and_falls_back_to_run_value,
        test_schema16_turns_sign_in_start_on_once,
        test_save_strips_runtime_tailnet,
        test_no_ray_leftovers_in_sources,
        test_resolve_local_ip_prefers_setting_then_tailnet_self,
    ]
    results = []
    failed = 0
    for test in tests:
        try:
            test()
            results.append({"test": test.__name__, "ok": True})
        except Exception as exc:
            failed += 1
            results.append({"test": test.__name__, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    print(
        json.dumps(
            {"suite": "fleet_lite", "passed": len(tests) - failed, "failed": failed, "results": results},
            indent=2,
        )
    )
    return 1 if failed else 0


if __name__ == "__main__":
    os.environ.setdefault("RCM_SKIP_UAC_FOR_TESTS", "1")
    raise SystemExit(main())

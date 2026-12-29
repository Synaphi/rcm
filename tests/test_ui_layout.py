import _path  # noqa: F401
import inspect
import json
import os
import re
import tempfile
from unittest import mock
import ray_monitor as rm


def test_content_fit_exact_margin_and_rows():
    got = rm.content_fit_geometry(
        text_width_px=700,
        char_width_px=8,
        node_count=5,
        row_height_px=18,
        chrome_width_px=100,
        chrome_height_px=300,
        work_area=(0, 0, 1920, 1080),
        current_xy=(30, 40),
        min_size=(620, 430),
    )
    assert got["desired_width"] == 816
    assert got["visible_rows"] == 6
    assert got["desired_height"] == 430
    assert (got["x"], got["y"]) == (30, 40)
    assert not got["horizontal_scroll"] and (not got["vertical_scroll"])


def test_content_fit_clamps_to_monitor_work_area():
    got = rm.content_fit_geometry(
        text_width_px=2100,
        char_width_px=9,
        node_count=50,
        row_height_px=20,
        chrome_width_px=120,
        chrome_height_px=260,
        work_area=(1920, -200, 1366, 728),
        current_xy=(4000, -900),
        min_size=(620, 430),
    )
    assert (got["width"], got["height"]) == (1366, 728)
    assert (got["x"], got["y"]) == (1920, -200)
    assert got["horizontal_scroll"] and got["vertical_scroll"]
    assert got["visible_rows"] == 51


def test_content_fit_scrollbars_propagate_across_axes():
    common = dict(
        text_width_px=0,
        char_width_px=1,
        node_count=0,
        row_height_px=1,
        work_area=(0, 0, 1000, 1000),
        current_xy=(0, 0),
        min_size=(1, 1),
        right_margin_chars=0,
        spare_rows=0,
        vertical_scrollbar_width_px=10,
        horizontal_scrollbar_height_px=10,
    )
    got = rm.content_fit_geometry(chrome_width_px=991, chrome_height_px=1001, **common)
    assert got["vertical_scroll"] and got["horizontal_scroll"]
    assert (got["desired_width"], got["desired_height"]) == (1001, 1011)
    got = rm.content_fit_geometry(chrome_width_px=1001, chrome_height_px=991, **common)
    assert got["horizontal_scroll"] and got["vertical_scroll"]
    assert (got["desired_width"], got["desired_height"]) == (1011, 1001)
    got = rm.content_fit_geometry(chrome_width_px=990, chrome_height_px=990, **common)
    assert not got["horizontal_scroll"] and (not got["vertical_scroll"])
    assert (got["desired_width"], got["desired_height"]) == (990, 990)


def test_content_fit_scrollbar_fixpoint_boundary_property():
    for base_w in (982, 983, 999, 1000, 1001):
        for base_h in (982, 983, 999, 1000, 1001):
            got = rm.content_fit_geometry(
                text_width_px=0,
                char_width_px=1,
                node_count=0,
                row_height_px=1,
                chrome_width_px=base_w,
                chrome_height_px=base_h,
                work_area=(0, 0, 1000, 1000),
                min_size=(1, 1),
                right_margin_chars=0,
                spare_rows=0,
                vertical_scrollbar_width_px=18,
                horizontal_scrollbar_height_px=18,
            )
            horizontal = base_w > 1000
            vertical = base_h > 1000
            for _ in range(2):
                horizontal = horizontal or base_w + (18 if vertical else 0) > 1000
                vertical = vertical or base_h + (18 if horizontal else 0) > 1000
            assert got["horizontal_scroll"] is horizontal
            assert got["vertical_scroll"] is vertical
            assert got["desired_width"] == base_w + (18 if vertical else 0)
            assert got["desired_height"] == base_h + (18 if horizontal else 0)


def test_manual_fit_resyncs_dpi_before_content():
    src = inspect.getsource(rm.RayApp._do_fit_monitor)
    monitor = src.index("_fit_to_monitor")
    content = src.index("_fit_to_content")
    assert monitor < content
    assert 'reason="button"' in src
    assert "apply_geometry=False" in src
    assert "tk.call" not in inspect.getsource(rm.RayApp._fit_to_content)


def test_startup_runs_content_fit_once_after_monitor_fit():
    src = inspect.getsource(rm.RayApp.__init__)
    assert "self.after(160, self._auto_fit_startup)" in src
    startup = inspect.getsource(rm.RayApp._auto_fit_startup)
    assert '_auto_fit_monitor(reason="startup")' in startup
    assert "self.after(500, self._auto_fit_startup_content)" in startup
    content = inspect.getsource(rm.RayApp._auto_fit_startup_content)
    assert "_fit_to_content(persist=True)" in content


def test_settings_are_english_professional_and_dpi_safe():
    src = inspect.getsource(rm.SettingsDialog)
    for marker in (
        'self.title("Settings")',
        '"General", "This PC and startup"',
        '"Network", "Tailscale and firewall"',
        '"Monitoring", "Health thresholds"',
        '"Nodes & RDP", "Machines and access"',
        '"Help", "Guides in 5 languages"',
        'text="Language:"',
        '"Copy help"',
        '"English", "한국어", "日本語", "Español", "中文"',
        '"Save changes"',
        '"Cancel"',
    ):
        assert marker in src
    assert "RCMSettings" in src and "Tahoma" in src
    assert "self._ACCENT_SOFT if selected else self._SIDEBAR" in src
    assert "tk.Listbox" not in src
    assert "_SURFACE = GRAY" in src
    assert "_ACCENT = BLUE98" in src
    assert "tk.LabelFrame" in src
    assert 'relief="groove"' in src
    assert 'relief="raised"' in src
    assert 'relief="sunken"' in src
    assert "#f5f7fa" not in src and "#1769e0" not in src
    assert 'style="Settings.Treeview"' in src
    assert "rowheight=scaled_px(22, self._ui_scale)" in src
    assert "xscrollcommand=self._nodes_xview_changed" in src
    assert "yscrollcommand=self._nodes_yview_changed" in src
    assert "def _refresh_node_scrollbars" in src
    assert "column_width = max(" in src
    assert "heading_font.measure(headings[col])" in src
    assert "for index in range(6)" in src
    assert "Only Help content changes language" in src


def test_fit_refreshes_point_fonts_after_scaling_change():
    src = inspect.getsource(rm.RayApp._fit_to_monitor)
    scaling = src.index('self.tk.call("tk", "scaling", float(target))')
    refresh = src.index("self._refresh_ui_fonts()")
    assert scaling < refresh
    assert "_refresh_ui_fonts" in inspect.getsource(rm.RayApp._guard_ui_scaling)
    font_src = inspect.getsource(rm.RayApp._init_ui_fonts)
    for marker in ("RCMDefaultFont", "RCMMonoFont", "RCMDiagnosticFont"):
        assert marker in font_src
    fit_src = inspect.getsource(rm.RayApp._fit_to_content)
    assert "content_min_h" in fit_src and "fit_min_h" in fit_src


def test_new_pc_guide_and_node_registration_fields():
    dialog = object.__new__(rm.SettingsDialog)
    dialog.cfg = {"temp_port": 8866, "this": {"ip": "100.1.1.1"}}
    guide = rm.SettingsDialog._new_pc_guide_text(dialog)
    for marker in ("RCM HELP", "Add a PC", "Tailscale", "RDP", "100.1.1.1", "Check firewall"):
        assert marker in guide
    assert "Join" not in guide and "Python" not in guide
    editor = inspect.getsource(rm.SettingsDialog._node_editor)
    assert 'entry("RDP account:"' in editor
    assert 'entry("RDP port:"' in editor
    assert '"hidden": bool(hidden.get())' in editor
    assert "Ray CPUs" not in editor
    app = object.__new__(rm.RayApp)
    other = rm.NodeView(ip="100.2.2.2", hostname="NEWPC", alive=True)
    assert rm.RayApp._node_name(app, other) == "NEWPC"
    other.is_this = True
    assert rm.RayApp._node_name(app, other) == "NEWPC(me)"


def test_rdp_preflight_contract_and_address_formatting():
    assert rm.normalized_rdp_port(None) == 3389
    assert rm.normalized_rdp_port(3390) == 3390
    assert rm.rdp_target_address("100.1.1.2", 3390) == "100.1.1.2:3390"
    assert rm.rdp_target_address("fd7a::1", 3389) == "[fd7a::1]:3389"
    src = inspect.getsource(rm.RayApp._open_rdp)
    finish = inspect.getsource(rm.RayApp._finish_rdp_preflight)
    assert 'name="RdpPreflight"' in src
    assert "probe_remote_access" in src
    assert "messagebox.askyesno" in finish
    assert "_launch_rdp" in finish
    assert "listener" in finish


def test_rdp_file_reuses_only_matching_saved_username():
    app = object.__new__(rm.RayApp)
    with tempfile.TemporaryDirectory() as td, mock.patch.object(rm, "config_dir", return_value=td):
        with mock.patch.object(rm, "rdp_credential_matches", return_value=False) as matches:
            path = rm.RayApp._rdp_file_for(app, "100.64.0.15", "STUDY-PC\\demo")
            with open(path, encoding="utf-16") as handle:
                text = handle.read()
            assert "prompt for credentials:i:1" in text
            assert "username:s:STUDY-PC\\demo" in text
            matches.assert_called_once_with("100.64.0.15", "STUDY-PC\\demo")
        with mock.patch.object(rm, "rdp_credential_matches", return_value=True):
            path = rm.RayApp._rdp_file_for(app, "100.64.0.15", "STUDY-PC\\demo")
            with open(path, encoding="utf-16") as handle:
                text = handle.read()
            assert "prompt for credentials:i:0" in text


def test_node_table_columns_are_responsive_and_digit_stable():
    app = object.__new__(rm.RayApp)
    app._node_cols = {}
    head = rm.NodeView(ip="100.1.1.1", hostname="MAIN-PC", alive=True, name="MAIN-PC")
    me = rm.NodeView(ip="100.2.2.2", hostname="PC-02", alive=True, name="PC-02")
    me.is_this = True
    me.conn_label = "Wi:Office-5G"
    me.ram_used_gb, me.ram_total_gb = (15.0, 30.0)
    app._node_cols = app._node_col_widths([head, me], show_metrics=True)
    assert app._node_cols["name"] == len("PC-02(me)") == 9
    assert app._node_cols["conn"] == len("Wi:Office-5G") == 12
    assert "ray" not in app._node_cols
    header = app._node_row_header(show_metrics=True)
    pipes = [i for i, ch in enumerate(header) if ch == "|"]
    assert pipes, "metrics header must contain column separators"
    for node, temp in ((head, 54.0), (me, None)):
        row = app._node_row_line(node, temp, show_metrics=True)
        assert [i for i, ch in enumerate(row) if ch == "|"] == pipes
    me.os_cpu_pct = 100.0
    head.os_cpu_pct = 5.0
    me.temp_cpu_pkg = head.temp_cpu_pkg = 54.0
    app._node_cols = app._node_col_widths([head, me], show_metrics=True)
    for node in (head, me):
        row = app._node_row_line(node, 54.0, show_metrics=True)
        assert [i for i, ch in enumerate(row) if ch == "|"] == pipes
    me.temp_cpu_pkg, head.temp_gpu, head.gpu_load_pct = (104.0, 66.0, 100.0)
    for _ in range(2):
        app._node_cols = app._node_col_widths([head, me], show_metrics=True)
        assert (app._node_cols["use"], app._node_cols["temp"]) == (5, 6)
        header = app._node_row_header(show_metrics=True)
        wide = [i for i, ch in enumerate(header) if ch == "|"]
        assert wide[1] == pipes[1] + 3
        for node in (head, me):
            row = app._node_row_line(node, node.temp_cpu_pkg, show_metrics=True)
            assert [i for i, ch in enumerate(row) if ch == "|"] == wide
        me.temp_cpu_pkg, head.temp_gpu, head.gpu_load_pct = (54.0, None, None)
    app._node_cols = app._node_col_widths([head], show_metrics=True)
    assert app._node_cols["conn"] == 12
    assert app._node_cols["name"] == 9


def test_fit_measures_chrome_after_scrollbars_are_hidden():
    src = inspect.getsource(rm.RayApp._fit_to_content)
    hide = src.index("self._set_node_scrollbars(horizontal=False, vertical=False)")
    settle = src.index("self.update_idletasks()")
    viewport = src.index("self.nodes_list.winfo_width()")
    assert hide < settle < viewport


def test_fleet_node_records_merge_tailnet_and_overrides():
    tailnet = [
        {
            "ip": "100.1.1.1",
            "ts_name": "main-pc-ts",
            "os": "windows",
            "online": True,
            "agent": True,
            "is_self": True,
        },
        {
            "ip": "100.1.1.2",
            "ts_name": "LAPTOP-TS",
            "os": "windows",
            "online": False,
            "agent": True,
            "last_seen": "2026-09-30T00:00:00Z",
        },
        {"ip": "100.1.1.3", "ts_name": "linux-box", "os": "linux", "online": True, "agent": False},
        {"ip": "100.1.1.4", "ts_name": "old", "os": "windows", "online": False, "agent": True},
    ]
    cfg = {
        "_runtime_tailnet": tailnet,
        "node_overrides": {
            "100.1.1.1": {"name": "MAIN-PC"},
            "100.1.1.2": {"name": "Laptop", "rdp_user": "LAPTOP-TS\\user"},
            "100.1.1.4": {"hidden": True},
        },
    }
    rows = rm.fleet_node_records(cfg)
    assert [row["name"] for row in rows] == ["MAIN-PC", "Laptop", "linux-box"]
    assert rows[1]["rdp_user"] == "LAPTOP-TS\\user"
    assert rows[2]["agent"] is False
    cached = {"tailscale_cache": tailnet[:1], "node_overrides": {}}
    assert [r["ip"] for r in rm.fleet_node_records(cached)] == ["100.1.1.1"]
    records = rm.settings_node_records(cfg)
    assert [r["hidden"] for r in records] == [False, False, False, True]
    back = rm.overrides_from_records(records, cfg["node_overrides"])
    assert back == cfg["node_overrides"]
    assert rm._last_seen_age_sec("") is None
    assert rm._last_seen_age_sec("2026-09-06T22:16:29.1Z") > 0


def test_fleet_diagnosis_verdicts():
    online = rm.NodeView(ip="100.1.1.1", hostname="A", alive=True, name="A")
    online.os_cpu_pct = 10.0
    offline = rm.NodeView(ip="100.1.1.2", hostname="B", alive=False, name="B")
    view = rm.FleetView(nodes=[online, offline], alive_nodes=1)
    sev, line1, line2 = rm.diagnose_fleet_state(view)
    assert sev == "OK" and "PCs 1/2 online" in line1 and ("B" in line2)
    silent = rm.NodeView(ip="100.1.1.3", hostname="C", alive=True, name="C")
    view.nodes.append(silent)
    assert rm.diagnose_fleet_state(view)[0] == "WARN"
    linux = rm.NodeView(ip="100.1.1.4", hostname="L", alive=True, agent=False)
    only_linux = rm.FleetView(nodes=[online, linux], alive_nodes=2)
    assert rm.diagnose_fleet_state(only_linux)[0] == "OK"
    assert rm.diagnose_fleet_state(view, rcm_count=2)[0] == "WARN"
    assert rm.diagnose_fleet_state(view, metrics_open=False)[0] == "WARN"
    assert rm.diagnose_fleet_state(rm.FleetView())[0] == "WAIT"
    view.tailnet_error = "TimeoutError"
    view.nodes = [online]
    assert "Tailscale" in rm.diagnose_fleet_state(view)[1]


def test_linux_devices_are_never_rdp_targets():
    nodes = [
        {"name": "PC", "ip": "100.1.1.1", "agent": True, "rdp_user": "PC\\user"},
        {"name": "linux-box", "ip": "100.64.0.17", "agent": False, "rdp_user": "should-not-count"},
    ]
    targets = rm.rdp_targets(nodes)
    assert [n["name"] for n in targets] == ["PC"]
    assert 'getattr(node, "agent", True)' in inspect.getsource(rm.RayApp._rdp_target_node)


def test_control_server_lifetime_and_allowlist_are_derived():
    assert "want_server = True" in inspect.getsource(rm.RayApp._sync_metrics_runtime)
    assert rm.controller_allowlist(["100.64.0.16", "invalid", "100.64.0.16", "100.1.1.1"]) == [
        "100.64.0.16",
        "100.1.1.1",
    ]
    assert rm.controller_allowlist(None) == []
    assert "controller_allowlist" in inspect.getsource(rm.SettingsDialog._save)


def test_help_is_five_language_and_complete():
    dialog = object.__new__(rm.SettingsDialog)
    dialog.cfg = {"temp_port": 8866, "this": {"ip": "100.1.1.1"}}
    titles = {
        "English": "RCM HELP",
        "한국어": "RCM 도움말",
        "日本語": "RCM ヘルプ",
        "Español": "AYUDA DE RCM",
        "中文": "RCM 帮助",
    }
    documents = {}
    for language, title in titles.items():
        text = rm.SettingsDialog._settings_help_text(dialog, language)
        documents[language] = text
        assert text.startswith(title)
        assert "Update Fleet" not in text
        assert "controller_ips" in text
        assert "100.1.1.1" in text
        assert "Tailscale" in text
        assert len(text) > 1500
        for ray_word in ("ray start", "GCS", "Join", "head"):
            assert ray_word not in text, (language, ray_word)
    assert len(set(documents.values())) == 5
    english = documents["English"]
    for contract in (
        "Tailscale admin console",
        "Linux devices are listed",
        "It does not run Ray or any compute jobs.",
    ):
        assert contract in english


def test_application_chrome_is_english_outside_localized_help():
    targets = (
        rm.RayApp._finish_rdp_preflight,
        rm.RayApp._settings_credential_action,
        rm.LogViewerDialog,
    )
    for target in targets:
        assert re.search("[가-힣]", inspect.getsource(target)) is None


class _PasswordResponse:

    def __init__(self, payload, ok=True):
        self._payload = payload
        self.ok = ok

    def raise_for_status(self):
        if not self.ok:
            raise rm.requests.HTTPError("bad status")

    def json(self):
        return self._payload


def test_atomic_config_replace_and_failure_preserves_old_file():
    original_path = rm.CONFIG_PATH
    try:
        with tempfile.TemporaryDirectory() as td:
            rm.CONFIG_PATH = os.path.join(td, "config.json")
            with open(rm.CONFIG_PATH, "w", encoding="utf-8") as handle:
                json.dump({"value": "old"}, handle)
            assert rm.save_config({"value": "new"}, raise_on_error=True)
            with open(rm.CONFIG_PATH, encoding="utf-8") as handle:
                assert json.load(handle) == {"value": "new"}
            with mock.patch.object(rm.os, "replace", side_effect=OSError("locked")), mock.patch(
                "builtins.print"
            ):
                try:
                    rm.save_config({"value": "broken"}, raise_on_error=True)
                except OSError:
                    pass
                else:
                    raise AssertionError("save_config must surface atomic replace failure")
            with open(rm.CONFIG_PATH, encoding="utf-8") as handle:
                assert json.load(handle) == {"value": "new"}
            leftovers = [p for p in os.listdir(td) if ".tmp." in p]
            assert leftovers == [], leftovers
    finally:
        rm.CONFIG_PATH = original_path


def main():
    tests = [
        test_content_fit_exact_margin_and_rows,
        test_content_fit_clamps_to_monitor_work_area,
        test_content_fit_scrollbars_propagate_across_axes,
        test_content_fit_scrollbar_fixpoint_boundary_property,
        test_manual_fit_resyncs_dpi_before_content,
        test_startup_runs_content_fit_once_after_monitor_fit,
        test_settings_are_english_professional_and_dpi_safe,
        test_fit_refreshes_point_fonts_after_scaling_change,
        test_new_pc_guide_and_node_registration_fields,
        test_rdp_preflight_contract_and_address_formatting,
        test_rdp_file_reuses_only_matching_saved_username,
        test_node_table_columns_are_responsive_and_digit_stable,
        test_fit_measures_chrome_after_scrollbars_are_hidden,
        test_fleet_node_records_merge_tailnet_and_overrides,
        test_fleet_diagnosis_verdicts,
        test_linux_devices_are_never_rdp_targets,
        test_control_server_lifetime_and_allowlist_are_derived,
        test_help_is_five_language_and_complete,
        test_application_chrome_is_english_outside_localized_help,
        test_atomic_config_replace_and_failure_preserves_old_file,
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
            {"suite": "ui_layout", "passed": len(tests) - failed, "failed": failed, "results": results},
            indent=2,
        )
    )
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

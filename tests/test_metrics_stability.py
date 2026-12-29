import _path  # noqa: F401
import json
import os
import sys
import tempfile
import threading
import time
import ray_monitor as rm
import sensor_poller as sp
import temps_server as ts


def make_node():
    return rm.NodeView(ip="100.64.0.11", hostname="OFFICE-PC", alive=True, name="OFFICE-PC", is_this=True)


def make_monitor():
    cfg = dict(rm.DEFAULT_CONFIG)
    cfg["metrics_timeout_sec"] = 3.0
    return rm.FleetMonitor(cfg, lambda view: None)


def fill_metrics(node):
    node.temp_cpu_pkg = 55.0
    node.temp_cpu_max = 58.0
    node.temp_error = ""
    node.os_cpu_pct = 31.0
    node.ram_total_gb = 32.0
    node.ram_used_gb = 10.0
    node.ram_available_gb = 22.0
    node.ram_pct = 31.2
    node.disks = [{"name": "C:", "present": True, "pct": 41.0, "active": True}]
    node.disk_io_bps = 1234.0
    node.disk_active = True
    node.disk_error = ""
    node.net_down_bps = 1000.0
    node.net_up_bps = 200.0
    node.ping_ms = 3.0
    node.net_down_total_bytes = 100000.0
    node.net_up_total_bytes = 20000.0
    node.metrics_uptime_sec = 99.0
    node.metrics_ts = time.time()
    node.conn_label = "Wi:test"
    node.conn_type = "Wi"
    node.conn_name = "test"
    node.conn_category = "Private"
    node.net_error = ""
    node.metrics_error = ""


def test_metrics_payload_uses_cache():
    original_temp_payload = ts.temp_payload
    original_system_metrics = ts._system_metrics
    try:
        calls = {"system": 0}

        def temp_payload():
            return {"cpu_pkg": 55.0, "error": "", "ts": 123.0}

        def system_metrics():
            calls["system"] += 1
            return {"os_cpu_pct": 99.0}

        ts.temp_payload = temp_payload
        ts._system_metrics = system_metrics
        with ts._METRICS_LOCK:
            ts._METRICS_CACHE = {
                "os_cpu_pct": 12.5,
                "ram_total_gb": 32.0,
                "disks": [{"name": "C:", "present": True, "pct": 42.0}],
                "metrics_ts": time.time() - 0.5,
            }
        payload = ts.metrics_payload()
        assert payload["cpu_pkg"] == 55.0
        assert payload["os_cpu_pct"] == 12.5
        assert payload["disks"][0]["pct"] == 42.0
        assert 0.0 <= payload["metrics_age_sec"] < 5.0
        assert calls["system"] == 0, "metrics_payload must not collect synchronously"
        payload["disks"][0]["pct"] = 7.0
        cached = ts.cached_system_metrics()
        assert cached["disks"][0]["pct"] == 42.0, "cache must copy nested disks"
    finally:
        ts.temp_payload = original_temp_payload
        ts._system_metrics = original_system_metrics


def test_localnetwork_keeps_wifi_or_ethernet_identity():
    assert ts._compact_conn_label("Wi", "Home-5G", "Priv", "Local") == "Wi:Home-5G"
    assert ts._compact_conn_label("Eth", "Network", "Priv", "Local") == "Eth:Priv"
    assert ts._compact_conn_label("Local", "Unknown", "Priv", "Local") == "Local"
    assert ts._compact_conn_label("Wi", "Home-5G", "Priv", "Offline") == "Offline"


def test_connection_helpers_preserve_utf8_network_names():
    from unittest import mock

    name = "우리집:WiFi-🌈"
    calls = []

    class PipeProcess:

        def __init__(self, args, **kwargs):
            calls.append(args)
            assert kwargs["encoding"] == "utf-8", kwargs
            assert kwargs["stdin"] == ts.subprocess.DEVNULL
            if args[0] == "powershell":
                assert "[Console]::OutputEncoding" in args[-1]
                self.raw = json.dumps(
                    {
                        "Name": "별도 프로필 이름",
                        "InterfaceAlias": "Wi-Fi",
                        "NetworkCategory": 1,
                        "IPv4Connectivity": 4,
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
            else:
                assert args == ["cmd.exe", "/d", "/c", "chcp 65001 >nul & netsh wlan show interfaces"]
                self.raw = (
                    "설명 : 무선 어댑터\nBSSID : aa:bb:cc\nSSID extra : wrong\nSSID : " + name
                ).encode("utf-8")
            self.encoding, self.errors = (kwargs["encoding"], kwargs["errors"])

        def communicate(self, timeout):
            return (self.raw.decode(self.encoding, errors=self.errors), "")

    with mock.patch.object(ts.subprocess, "Popen", PipeProcess):
        result = ts._probe_connection_summary()
    assert len(calls) == 2, calls
    assert result["conn_name"] == name, result
    assert result["conn_label"] == "Wi:" + name[:9], result


def test_lossy_netsh_name_keeps_unicode_profile_fallback():
    from unittest import mock

    profile = {"Name": "병원 Wi-Fi", "InterfaceAlias": "Wi-Fi", "NetworkCategory": 1, "IPv4Connectivity": 4}
    with mock.patch.object(ts, "_powershell_profiles", return_value=[profile]), mock.patch.object(
        ts, "_run_hidden", return_value="SSID : �wrong"
    ):
        result = ts._probe_connection_summary()
    assert result["conn_name"] == profile["Name"], result


def test_storage_temperature_selects_only_physical_ssd_containing_c():

    class DotNetProperty:

        def __init__(self, value):
            self._value = value

        def GetValue(self, _obj):
            return self._value

    class DotNetType:

        def __init__(self, members):
            self._members = members

        def GetProperty(self, name):
            if name in self._members:
                return DotNetProperty(self._members[name])
            return None

    class Partition:

        def __init__(self, drive):
            self._drive = drive

        def __getattr__(self, name):
            if name == "GetType":
                return lambda: DotNetType({"DriveLetter": self._drive})
            raise AttributeError(f"'IPartition' object has no attribute {name!r}")

    class Storage:

        def __init__(self, drives):
            self.Partitions = [Partition(drive) for drive in drives]

    class Sensor:
        SensorType = "Temperature"

        def __init__(self, name, value):
            self.Name = name
            self.Value = value

    class Hardware:
        HardwareType = "Storage"

        def __init__(self, drives, sensors):
            self._storage = Storage(drives)
            self.Sensors = sensors

        def Update(self):
            pass

        def GetType(self):
            return DotNetType({"Storage": self._storage})

        @property
        def Storage(self):
            raise AttributeError("'IHardware' object has no attribute 'Storage'")

    c_ssd = Hardware(
        ["C:", "F:"],
        [
            Sensor("Critical Temperature", 85.0),
            Sensor("Temperature #1", 51.0),
            Sensor("Composite Temperature", 44.0),
        ],
    )
    second_ssd = Hardware(["D:"], [Sensor("Composite Temperature", 61.0)])
    poller = sp.LHMSensorPoller()
    poller._computer = type("Computer", (), {"Hardware": [c_ssd, second_ssd]})()
    poller._opened = True
    reading = poller.read()
    assert reading.storage_temps_c == {"C:": 44.0}
    assert reading.to_dict()["storage_temps_c"] == {"C:": 44.0}


def test_disk_metrics_attaches_fresh_c_ssd_temperature_only():
    original_last = ts.sensor_poller.last
    original_disk_usage = ts.psutil.disk_usage
    original_disk_activity = ts._disk_activity
    reading = sp.TempReading(storage_temps_c={"C:": 43.6, "D:": 58.0}, ts=time.time())
    usage = type("Usage", (), {"total": 1024**3, "used": 512**3, "free": 512**3, "percent": 50.0})()
    try:
        ts.sensor_poller.last = lambda: reading
        ts.psutil.disk_usage = lambda root: usage
        ts._disk_activity = lambda: (0.0, False)
        disks = ts._probe_disk_metrics()["disks"]
        by_drive = {item["drive"]: item for item in disks}
        assert by_drive["C:"]["temperature_c"] == 43.6
        assert list(by_drive) == ["C:"]
    finally:
        ts.sensor_poller.last = original_last
        ts.psutil.disk_usage = original_disk_usage
        ts._disk_activity = original_disk_activity


def test_node_disk_text_places_ssd_temperature_to_capacity_right():
    app = object.__new__(rm.RayApp)
    node = make_node()
    node.disks = [{"drive": "C:", "present": True, "pct": 50.0, "active": False, "temperature_c": 44.0}]
    text = app._node_disk_text(node)
    assert text == "C  50% 44°"
    assert len(text) <= rm.NODE_DISK_COL_WIDTH


def test_background_metrics_lifecycle_is_nonblocking_and_generation_safe():
    original_system_metrics = ts._system_metrics
    ts.stop_background_metrics()
    with ts._METRICS_LOCK:
        ts._METRICS_CACHE = {}
    old_entered = threading.Event()
    old_release = threading.Event()
    new_entered = threading.Event()
    phase = {"value": "old"}

    def staged_metrics():
        if phase["value"] == "old":
            old_entered.set()
            old_release.wait(timeout=3.0)
            return {"os_cpu_pct": 11.0, "disks": [], "metrics_ts": time.time()}
        new_entered.set()
        return {"os_cpu_pct": 77.0, "disks": [], "metrics_ts": time.time()}

    try:
        ts._system_metrics = staged_metrics
        start = time.perf_counter()
        ts.start_background_metrics(interval_sec=10.0)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        assert elapsed_ms < 200.0, f"start blocked for {elapsed_ms:.1f}ms"
        assert old_entered.wait(timeout=1.0), "old poller did not start"
        stopper = threading.Thread(target=ts.stop_background_metrics)
        stopper.start()
        time.sleep(0.05)
        phase["value"] = "new"
        ts.start_background_metrics(interval_sec=10.0)
        assert new_entered.wait(timeout=1.0), "new poller did not start"
        old_release.set()
        stopper.join(timeout=7.0)
        assert not stopper.is_alive(), "stop_background_metrics did not finish"
        time.sleep(0.05)
        cached = ts.cached_system_metrics()
        assert cached.get("os_cpu_pct") == 77.0, cached
    finally:
        old_release.set()
        ts.stop_background_metrics()
        ts._system_metrics = original_system_metrics
        with ts._METRICS_LOCK:
            ts._METRICS_CACHE = {}


def test_single_timeout_keeps_last_good_metrics():
    mon = make_monitor()
    node = make_node()
    fill_metrics(node)
    mon._remember_metric_cache(node)
    mon._note_metric_soft_miss(node, "timeout")
    assert node.os_cpu_pct == 31.0
    assert node.ram_used_gb == 10.0
    assert node.disks and node.disks[0]["pct"] == 41.0
    assert node.net_down_bps == 1000.0
    assert node.ping_ms is None
    assert node.conn_label == "Wi:test"
    assert node.metrics_error == "timeout (stale)"
    with mon._metrics_lock:
        assert node.ip in mon._metrics_cache
        assert node.ip not in mon._metrics_skip_until


def test_second_timeout_blanks_and_backs_off():
    mon = make_monitor()
    node = make_node()
    fill_metrics(node)
    mon._remember_metric_cache(node)
    before = time.monotonic()
    mon._note_metric_soft_miss(node, "timeout")
    mon._note_metric_soft_miss(node, "timeout")
    assert node.os_cpu_pct is None
    assert node.ram_used_gb is None
    assert node.disks == []
    assert node.metrics_error == "timeout"
    with mon._metrics_lock:
        assert node.ip not in mon._metrics_cache
        assert mon._metrics_skip_until[node.ip] >= before + 4.5


def test_fetch_timeout_path_keeps_then_clears_cached_metrics():
    mon = make_monitor()
    cached = make_node()
    fill_metrics(cached)
    mon._remember_metric_cache(cached)
    node = make_node()
    urls = []
    original_get = rm.requests.get

    def timeout_get(url, timeout, allow_redirects):
        urls.append((url, timeout))
        raise rm.requests.Timeout("simulated timeout")

    try:
        rm.requests.get = timeout_get
        mon._enrich_metrics([node])
        assert urls and urls[-1][0] == "http://127.0.0.1:8866/metrics"
        assert urls[-1][1] == 3.0
        assert node.os_cpu_pct == 31.0
        assert node.ram_used_gb == 10.0
        assert node.disks and node.disks[0]["pct"] == 41.0
        assert node.net_down_bps == 1000.0
        assert node.ping_ms is None
        assert node.conn_label == "Wi:test"
        assert node.metrics_error == "timeout (stale)"
        with mon._metrics_lock:
            assert node.ip in mon._metrics_cache
            assert node.ip not in mon._metrics_skip_until
        before = time.monotonic()
        mon._enrich_metrics([node])
        assert node.os_cpu_pct is None
        assert node.ram_used_gb is None
        assert node.disks == []
        assert node.net_down_bps is None
        assert node.conn_label == ""
        assert node.metrics_error == "timeout"
        with mon._metrics_lock:
            assert node.ip not in mon._metrics_cache
            assert mon._metrics_skip_until[node.ip] >= before + 4.5
    finally:
        rm.requests.get = original_get


def test_reported_metrics_age_keeps_last_known_values_and_marks_age():
    mon = make_monitor()
    node = make_node()
    original_get = rm.requests.get

    class FakeElapsed:

        def total_seconds(self):
            return 0.004

    class FakeResponse:
        ok = True
        status_code = 200
        elapsed = FakeElapsed()

        def json(self):
            return {
                "cpu_pkg": 55.0,
                "cpu_max": 58.0,
                "gpu": None,
                "error": "",
                "os_cpu_pct": 99.0,
                "ram_total_gb": 32.0,
                "ram_used_gb": 31.0,
                "ram_available_gb": 1.0,
                "ram_pct": 96.0,
                "disks": [{"name": "C:", "present": True, "pct": 91.0}],
                "disk_io_bps": 1000.0,
                "disk_active": True,
                "disk_error": "",
                "net_down_bps": 1000.0,
                "net_up_bps": 200.0,
                "net_down_total_bytes": 123.0,
                "net_up_total_bytes": 45.0,
                "metrics_uptime_sec": 120.0,
                "metrics_ts": time.time() + 8.0,
                "metrics_age_sec": 30.0,
                "conn_label": "Wi:test",
                "conn_type": "Wi",
                "conn_name": "test",
                "conn_category": "Private",
                "net_error": "",
                "metrics_error": "",
            }

    try:
        rm.requests.get = lambda url, timeout, allow_redirects: FakeResponse()
        mon._fetch_one_metrics(node, 8866, 3.0)
        assert node.temp_cpu_pkg == 55.0
        assert node.ping_ms == 4.0
        assert node.os_cpu_pct == 99.0
        assert node.ram_used_gb == 31.0
        assert node.disks and node.disks[0]["pct"] == 91.0
        assert node.net_down_bps == 1000.0
        assert node.conn_label == "Wi:test"
        assert node.metrics_stale_sec == 30.0
        assert node.metrics_ts is not None
        assert node.metrics_error.startswith("metrics stale ")
    finally:
        rm.requests.get = original_get


def test_clock_skew_does_not_blank_advancing_legacy_metrics():
    mon = make_monitor()
    node = make_node()
    node.is_this = False
    original_get = rm.requests.get
    payload = {
        "cpu_pkg": 55.0,
        "cpu_max": 58.0,
        "gpu": None,
        "error": "",
        "os_cpu_pct": 42.0,
        "ram_total_gb": 32.0,
        "ram_used_gb": 12.0,
        "ram_available_gb": 20.0,
        "ram_pct": 37.5,
        "disks": [{"name": "C:", "present": True, "pct": 41.0}],
        "disk_io_bps": 1000.0,
        "disk_active": True,
        "disk_error": "",
        "net_down_bps": 1000.0,
        "net_up_bps": 200.0,
        "net_down_total_bytes": 123.0,
        "net_up_total_bytes": 45.0,
        "metrics_uptime_sec": 120.0,
        "metrics_ts": time.time() - 8.1,
        "conn_label": "Wi:test",
        "conn_type": "Wi",
        "conn_name": "test",
        "conn_category": "Private",
        "net_error": "",
        "metrics_error": "",
    }

    class FakeElapsed:

        def total_seconds(self):
            return 0.004

    class FakeResponse:
        ok = True
        status_code = 200
        elapsed = FakeElapsed()

        def json(self):
            return dict(payload)

    try:
        rm.requests.get = lambda url, timeout, allow_redirects: FakeResponse()
        mon._fetch_one_metrics(node, 8866, 3.0)
        assert node.os_cpu_pct == 42.0
        assert node.ram_used_gb == 12.0
        assert node.metrics_error == ""
        with mon._metrics_lock:
            mon._metrics_remote_progress[node.ip] = (payload["metrics_ts"], time.monotonic() - 30.0)
        payload["metrics_ts"] += 1.5
        mon._fetch_one_metrics(node, 8866, 3.0)
        assert node.os_cpu_pct == 42.0
        assert node.ram_used_gb == 12.0
        assert node.metrics_error == ""
        assert node.metrics_age_sec == 0.0
    finally:
        rm.requests.get = original_get


def test_local_metrics_uses_loopback_and_timeout_3s():
    src = open(rm.__file__, encoding="utf-8").read()
    assert '"metrics_timeout_sec": 3.0' in src
    assert 'host = "127.0.0.1" if getattr(node, "is_this", False) else node.ip' in src
    assert 'requests.get(f"http://{host}:{port}/metrics"' in src
    assert 'requests.get(f"http://{node.ip}:{port}/metrics"' not in src


def test_config_migrates_metriccache_defaults():
    original_config_path = rm.CONFIG_PATH
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "config.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"schema_version": 10, "temp_port": 18871, "metrics_timeout_sec": 1.5}, f)
        try:
            rm.CONFIG_PATH = path
            cfg = rm.load_config()
            assert cfg["schema_version"] == rm.DEFAULT_CONFIG["schema_version"]
            assert cfg["temp_port"] == 8866
            assert cfg["metrics_timeout_sec"] == 3.0
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
            assert saved["schema_version"] == rm.DEFAULT_CONFIG["schema_version"]
            assert saved["temp_port"] == 8866
            assert saved["metrics_timeout_sec"] == 3.0
        finally:
            rm.CONFIG_PATH = original_config_path


def test_test_temp_port_override_does_not_persist():
    original_config_path = rm.CONFIG_PATH
    old_skip = os.environ.get("RCM_SKIP_UAC_FOR_TESTS")
    old_port = os.environ.get("RCM_TEST_TEMP_PORT")
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "config.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"schema_version": 11, "temp_port": 8866, "metrics_timeout_sec": 3.0}, f)
        try:
            rm.CONFIG_PATH = path
            os.environ["RCM_SKIP_UAC_FOR_TESTS"] = "1"
            os.environ["RCM_TEST_TEMP_PORT"] = "18872"
            cfg = rm.load_config()
            assert cfg["temp_port"] == 18872
            rm.save_config(cfg)
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
            assert saved["temp_port"] == 8866
            assert "_persist_temp_port" not in saved
        finally:
            rm.CONFIG_PATH = original_config_path
            if old_skip is None:
                os.environ.pop("RCM_SKIP_UAC_FOR_TESTS", None)
            else:
                os.environ["RCM_SKIP_UAC_FOR_TESTS"] = old_skip
            if old_port is None:
                os.environ.pop("RCM_TEST_TEMP_PORT", None)
            else:
                os.environ["RCM_TEST_TEMP_PORT"] = old_port


def test_run_hidden_disowns_stdin_and_never_waits_unbounded():
    original_popen = ts.subprocess.Popen
    original_kill_tree = ts._kill_process_tree
    seen = {}
    tree = {"called": False}

    class FakeProc:
        pid = 4242

        def __init__(self):
            self.waits = []
            self.killed = False

        def communicate(self, timeout=None):
            self.waits.append(timeout)
            if len(self.waits) == 1:
                raise ts.subprocess.TimeoutExpired(cmd="fake", timeout=timeout)
            return ("recovered", "")

        def kill(self):
            self.killed = True

    proc = FakeProc()

    def fake_popen(args, **kwargs):
        seen.update(kwargs)
        return proc

    def fake_kill_tree(p):
        tree["called"] = True
        p.kill()

    try:
        ts.subprocess.Popen = fake_popen
        ts._kill_process_tree = fake_kill_tree
        out = ts._run_hidden(["fake"], timeout=2.0)
        assert out == "recovered"
        assert seen.get("stdin") == ts.subprocess.DEVNULL, seen
        assert tree["called"], "a timeout must kill the helper's whole tree"
        assert proc.killed
        assert proc.waits == [2.0, 1.0], proc.waits
    finally:
        ts.subprocess.Popen = original_popen
        ts._kill_process_tree = original_kill_tree


def test_watchdog_restarts_a_wedged_metrics_poller():
    original_system_metrics = ts._system_metrics
    original_wedge = ts._METRICS_WEDGE_SEC
    original_interval = ts._METRICS_WATCHDOG_INTERVAL_SEC
    original_cooldown = ts._METRICS_RESPAWN_COOLDOWN_SEC
    ts.stop_background_metrics()
    calls = {"n": 0}
    wedged = threading.Event()
    release = threading.Event()

    def staged_metrics():
        calls["n"] += 1
        if calls["n"] == 1:
            wedged.set()
            release.wait(timeout=10.0)
            return {"os_cpu_pct": 1.0, "disks": [], "metrics_ts": time.time()}
        return {"os_cpu_pct": 55.0, "disks": [], "metrics_ts": time.time()}

    try:
        ts._system_metrics = staged_metrics
        ts._METRICS_WEDGE_SEC = 0.2
        ts._METRICS_WATCHDOG_INTERVAL_SEC = 0.05
        ts._METRICS_RESPAWN_COOLDOWN_SEC = 0.3
        ts._METRICS_LAST_RESPAWN = 0.0
        ts._METRICS_RESPAWN_STREAK = 0
        ts._METRICS_RESPAWN_EXHAUSTED = False
        with ts._METRICS_LOCK:
            ts._METRICS_CACHE = {"disks": [], "metrics_ts": time.time() - 60.0}
        ts.start_background_metrics(interval_sec=0.05)
        assert wedged.wait(timeout=2.0), "poller never started"
        deadline = time.monotonic() + 5.0
        recovered = False
        while time.monotonic() < deadline:
            if ts.cached_system_metrics().get("os_cpu_pct") == 55.0:
                recovered = True
                break
            time.sleep(0.05)
        assert recovered, "watchdog did not replace the wedged poller"
    finally:
        release.set()
        ts.stop_background_metrics()
        ts._system_metrics = original_system_metrics
        ts._METRICS_WEDGE_SEC = original_wedge
        ts._METRICS_WATCHDOG_INTERVAL_SEC = original_interval
        ts._METRICS_RESPAWN_COOLDOWN_SEC = original_cooldown
        ts._METRICS_LAST_RESPAWN = 0.0
        ts._METRICS_RESPAWN_STREAK = 0
        ts._METRICS_RESPAWN_EXHAUSTED = False
        with ts._METRICS_LOCK:
            ts._METRICS_CACHE = {}


def test_connection_summary_never_blocks_its_caller():
    original_probe = ts._probe_connection_summary
    original_cache = ts._CONN_CACHE
    original_active = ts._CONN_PROBE_ACTIVE_SINCE
    entered = threading.Event()
    release = threading.Event()

    def wedged_probe():
        entered.set()
        release.wait(timeout=10.0)
        return ts._empty_connection_summary()

    try:
        ts._probe_connection_summary = wedged_probe
        with ts._CONN_LOCK:
            ts._CONN_CACHE = (time.time() - 3600.0, {"conn_label": "Wi:old"})
            ts._CONN_PROBE_ACTIVE_SINCE = None
        start = time.perf_counter()
        first = ts._connection_summary()
        second = ts._connection_summary()
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        assert elapsed_ms < 200.0, f"conn summary blocked for {elapsed_ms:.1f}ms"
        assert entered.wait(timeout=2.0), "probe never ran off-thread"
        assert first["conn_label"] == "Wi:old"
        assert second["conn_label"] == "Wi:old"
        assert first["conn_error"].startswith("conn probe stale"), first
    finally:
        release.set()
        time.sleep(0.15)
        ts._probe_connection_summary = original_probe
        with ts._CONN_LOCK:
            ts._CONN_CACHE = original_cache
            ts._CONN_PROBE_ACTIVE_SINCE = original_active


def test_stalled_producer_names_itself_in_its_own_payload():
    original_cache = ts._METRICS_CACHE
    try:
        with ts._METRICS_LOCK:
            ts._METRICS_CACHE = {
                "disks": [],
                "metrics_error": "",
                "metrics_ts": time.time() - (ts._METRICS_WEDGE_SEC + 5.0),
            }
        data = ts.cached_system_metrics()
        assert data["metrics_age_sec"] > ts._METRICS_WEDGE_SEC
        assert data["metrics_error"].startswith("poller stalled "), data
    finally:
        with ts._METRICS_LOCK:
            ts._METRICS_CACHE = original_cache


def test_degraded_row_shows_its_age_instead_of_a_frozen_reading():
    app = object.__new__(rm.RayApp)
    app._node_cols = {}
    node = make_node()
    node.alive = True
    node.temp_cpu_max = 51.0
    node.os_cpu_pct = 99.8
    node.metrics_stale_sec = 79152.9
    node.metrics_error = "metrics stale 79152.9s"
    assert app._metrics_degraded(node) is True
    line = app._node_row_line(node, node.temp_cpu_max, show_metrics=True)
    assert line.startswith(" ◐ "), line
    assert " 51°" in line
    assert " 21h " in line, line
    assert "100" not in line and "99" not in line, line
    node.metrics_stale_sec = None
    assert app._metrics_degraded(node) is False
    line = app._node_row_line(node, node.temp_cpu_max, show_metrics=True)
    assert line.startswith(" ● "), line
    assert "| 100 " in line, line
    node.os_cpu_pct = None
    node.metrics_error = "timeout"
    assert app._metrics_degraded(node) is True
    node.alive = False
    assert app._metrics_degraded(node) is False


def test_stale_age_text_stays_within_the_cpu_cell():
    app = object.__new__(rm.RayApp)
    for seconds, expected in (
        (0, "0s"),
        (9.6, "9s"),
        (61, "1m"),
        (3599, "59m"),
        (3600, "1h"),
        (79152.9, "21h"),
        (86400, "1d"),
        (86400 * 400, "99d"),
    ):
        text = app._stale_age_text(seconds)
        assert text == expected, (seconds, text)
        assert len(text) <= 4, text
    assert app._stale_age_text(None) == "--"


def test_disk_probe_never_blocks_the_metrics_poller():
    for thread in threading.enumerate():
        if thread.name == "DiskProbe":
            thread.join(timeout=5.0)
    original_probe = ts._probe_disk_metrics
    original_cache = ts._DISK_CACHE
    original_active = ts._DISK_PROBE_ACTIVE_SINCE
    entered = threading.Event()
    release = threading.Event()

    def wedged_probe():
        entered.set()
        release.wait(timeout=10.0)
        return ts._empty_disk_metrics()

    try:
        ts._probe_disk_metrics = wedged_probe
        with ts._DISK_LOCK:
            ts._DISK_CACHE = (
                time.time() - 3600.0,
                {
                    "disks": [{"drive": "C:", "pct": 41.0}],
                    "disk_io_bps": 1.0,
                    "disk_active": False,
                    "disk_error": "",
                },
            )
            ts._DISK_PROBE_ACTIVE_SINCE = None
        start = time.perf_counter()
        first = ts._disk_metrics()
        second = ts._disk_metrics()
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        assert elapsed_ms < 200.0, f"disk metrics blocked for {elapsed_ms:.1f}ms"
        assert entered.wait(timeout=2.0), "probe never ran off-thread"
        assert first["disks"][0]["pct"] == 41.0
        assert second["disks"][0]["pct"] == 41.0
        assert first["disk_error"].startswith("disk probe stale"), first
        first["disks"][0]["pct"] = 7.0
        assert ts._disk_metrics()["disks"][0]["pct"] == 41.0
    finally:
        release.set()
        time.sleep(0.15)
        ts._probe_disk_metrics = original_probe
        with ts._DISK_LOCK:
            ts._DISK_CACHE = original_cache
            ts._DISK_PROBE_ACTIVE_SINCE = original_active


def test_metrics_health_reports_a_stalled_poller():
    original_cache = ts._METRICS_CACHE
    try:
        with ts._METRICS_LOCK:
            ts._METRICS_CACHE = {"metrics_ts": time.time(), "disks": []}
        assert ts.metrics_health()["metrics_poller_ok"] is True
        with ts._METRICS_LOCK:
            ts._METRICS_CACHE = {"metrics_ts": time.time() - (ts._METRICS_WEDGE_SEC + 30.0), "disks": []}
        health = ts.metrics_health()
        assert health["metrics_poller_ok"] is False
        assert health["metrics_age_sec"] > ts._METRICS_WEDGE_SEC
        assert "metrics_respawns" in health
    finally:
        with ts._METRICS_LOCK:
            ts._METRICS_CACHE = original_cache


def test_a_replaced_poller_ends_when_its_slow_call_returns():
    originals = (ts._system_metrics, ts._METRICS_CACHE)
    release = threading.Event()
    calls = []

    def slow():
        calls.append(threading.current_thread().name)
        if len(calls) <= 3:
            release.wait(10)
        return {"metrics_ts": time.time(), "by": threading.current_thread().name}

    before = set(threading.enumerate())
    ts._system_metrics = slow
    try:
        started = []
        for count in (1, 2, 3):
            ts._spawn_metrics_worker(0.02)
            started.append(ts._METRICS_THREAD)
            deadline = time.monotonic() + 5
            while len(calls) < count and time.monotonic() < deadline:
                time.sleep(0.005)
        assert len(set(calls)) == 3, calls
        release.set()
        for old in started[:2]:
            old.join(timeout=5)
            assert not old.is_alive(), f"{old.name} still collects"
        assert started[2].is_alive()
        del calls[:]
        calls.extend(["x"] * 4)
        time.sleep(0.3)
        assert set(calls[4:]) == {started[2].name}, set(calls[4:])
        assert ts._METRICS_CACHE.get("by") == started[2].name
        ts._spawn_metrics_worker(0.02, threading.Event())
        assert ts._METRICS_THREAD is started[2] and started[2].is_alive()
    finally:
        release.set()
        ts.stop_background_metrics()
        ts._system_metrics, ts._METRICS_CACHE = originals
    left = [t.name for t in set(threading.enumerate()) - before if t.name.startswith("SysMetricsPoll")]
    assert not left, left


def test_process_list_needs_no_helper_process():
    original = rm.subprocess.Popen

    def refuse(*_a, **_kw):
        raise AssertionError("started a helper process")

    rm.subprocess.Popen = refuse
    try:
        me = os.path.basename(sys.executable)
        assert os.getpid() in rm._image_pids(me.upper())
        assert rm._process_count("no-such-program.exe") == 0
        pids, error = rm._rcm_process_pids_checked()
        assert error == "" and isinstance(pids, list)
    finally:
        rm.subprocess.Popen = original


def test_respawn_cooldown_backs_off_and_is_capped():
    original_streak = ts._METRICS_RESPAWN_STREAK
    try:
        ts._METRICS_RESPAWN_STREAK = 0
        base = ts._respawn_cooldown_sec()
        assert base == ts._METRICS_RESPAWN_COOLDOWN_SEC
        ts._METRICS_RESPAWN_STREAK = 3
        assert ts._respawn_cooldown_sec() == base * 8
        ts._METRICS_RESPAWN_STREAK = 99
        assert ts._respawn_cooldown_sec() == ts._METRICS_RESPAWN_COOLDOWN_MAX_SEC
    finally:
        ts._METRICS_RESPAWN_STREAK = original_streak


def _bare_app(startup_sha=""):
    app = object.__new__(rm.RayApp)
    app.cfg = dict(rm.DEFAULT_CONFIG)
    app._startup_binary_sha = startup_sha
    return app


def test_health_reports_running_build_and_guard_state():
    app = _bare_app(startup_sha="D" * 64)
    app.ip = "100.64.0.12"
    app.cpus = 8
    snapshot = app._health_snapshot()
    assert snapshot["node_source"] == "tailscale"
    assert snapshot["local_ip"] == "100.64.0.12"
    for ray_field in ("role", "head_ip", "cluster_epoch", "ray_firewall_ready"):
        assert ray_field not in snapshot
    assert snapshot["sha256"] == "D" * 64
    assert snapshot["sha256_source"] == "startup"
    assert isinstance(snapshot["singleton_guard"], str) and snapshot["singleton_guard"]
    app._startup_binary_sha = "not-a-sha"
    assert "sha256" not in app._health_snapshot()


def main():
    tests = [
        test_metrics_payload_uses_cache,
        test_localnetwork_keeps_wifi_or_ethernet_identity,
        test_connection_helpers_preserve_utf8_network_names,
        test_lossy_netsh_name_keeps_unicode_profile_fallback,
        test_storage_temperature_selects_only_physical_ssd_containing_c,
        test_disk_metrics_attaches_fresh_c_ssd_temperature_only,
        test_node_disk_text_places_ssd_temperature_to_capacity_right,
        test_background_metrics_lifecycle_is_nonblocking_and_generation_safe,
        test_single_timeout_keeps_last_good_metrics,
        test_second_timeout_blanks_and_backs_off,
        test_fetch_timeout_path_keeps_then_clears_cached_metrics,
        test_reported_metrics_age_keeps_last_known_values_and_marks_age,
        test_clock_skew_does_not_blank_advancing_legacy_metrics,
        test_local_metrics_uses_loopback_and_timeout_3s,
        test_config_migrates_metriccache_defaults,
        test_test_temp_port_override_does_not_persist,
        test_run_hidden_disowns_stdin_and_never_waits_unbounded,
        test_watchdog_restarts_a_wedged_metrics_poller,
        test_connection_summary_never_blocks_its_caller,
        test_stalled_producer_names_itself_in_its_own_payload,
        test_degraded_row_shows_its_age_instead_of_a_frozen_reading,
        test_stale_age_text_stays_within_the_cpu_cell,
        test_disk_probe_never_blocks_the_metrics_poller,
        test_metrics_health_reports_a_stalled_poller,
        test_respawn_cooldown_backs_off_and_is_capped,
        test_a_replaced_poller_ends_when_its_slow_call_returns,
        test_process_list_needs_no_helper_process,
        test_health_reports_running_build_and_guard_state,
    ]
    results, failed = ([], 0)
    for test in tests:
        try:
            test()
            results.append({"test": test.__name__, "ok": True})
        except AssertionError as exc:
            failed += 1
            results.append({"test": test.__name__, "ok": False, "error": str(exc)})
    print(
        json.dumps(
            {
                "suite": "metrics_stability",
                "version": rm.APP_VERSION,
                "passed": len(tests) - failed,
                "failed": failed,
                "results": results,
            },
            indent=2,
        )
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

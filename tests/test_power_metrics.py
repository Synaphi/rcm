import _path  # noqa: F401
import json
import time
import unittest
from types import SimpleNamespace as NS
from unittest import mock
import ray_monitor as rm
import sensor_poller as sp
import temps_server as ts


def sensor(name, value, kind="Power"):
    return NS(Name=name, Value=value, SensorType=kind)


def hardware(kind, *sensors):
    return NS(HardwareType=kind, Name=kind, Sensors=sensors, Update=lambda: None)


class PowerTests(unittest.TestCase):

    def read(self, *devices):
        poller = sp.LHMSensorPoller()
        poller._opened = True
        poller._computer = NS(Hardware=devices)
        with mock.patch.object(sp, "_nvidia_smi_temp", return_value=None), mock.patch.object(
            sp, "_cpu_power_access", return_value=True
        ):
            return poller.read()

    def test_package_only_no_core_rail_or_igpu_double_count(self):
        reading = self.read(
            hardware(
                "Cpu",
                sensor("CPU Package", 65),
                sensor("CPU Cores", 40),
                sensor("Package", 90),
                sensor("CPU Package", 52, "Temperature"),
            ),
            hardware(
                "GpuNvidia",
                sensor("GPU Package", 150),
                sensor("GPU Core", 100),
                sensor("12VHPWR Connector", 140),
            ),
            hardware("GpuAmd", sensor("GPU Package", 20)),
        )
        self.assertEqual(reading.cpu_power_w, 65)
        self.assertEqual(reading.gpu_power_w, 150)
        self.assertEqual(reading.cpu_pkg, 52)

    def test_gpu_temperature_is_the_cards_core(self):
        t = "Temperature"
        card = hardware(
            "GpuNvidia",
            sensor("GPU Hot Spot", 84, t),
            sensor("GPU Core", 71, t),
            sensor("GPU Memory Junction", 88, t),
        )
        self.assertEqual(self.read(card).gpu, 71)
        self.assertEqual(self.read(hardware("GpuNvidia", sensor("GPU Hot Spot", 84, t))).gpu, 84)
        self.assertIsNone(self.read(hardware("GpuAmd", sensor("GPU VR SoC", 50, t))).gpu)

    def test_gpu_load_of_a_card_and_of_built_in_graphics(self):
        l = "Load"
        card = hardware(
            "GpuNvidia", sensor("GPU Core", 85.4, l), sensor("GPU Memory", 97, l), sensor("D3D 3D", 40, l)
        )
        amd = hardware(
            "GpuAmd",
            sensor("GPU Core", 0.0, l),
            sensor("D3D 3D", 3.8089, l),
            sensor("D3D Video Decode 1", 1, l),
            sensor("D3D Dedicated Memory", 70, l),
        )
        self.assertEqual(self.read(card).gpu_load_pct, 85.4)
        self.assertEqual(self.read(amd).gpu_load_pct, 3.8)
        self.assertEqual(self.read(amd, card).gpu_load_pct, 85.4)
        self.assertEqual(self.read(hardware("GpuIntel", sensor("D3D 3D", 0, l))).gpu_load_pct, 0)
        self.assertEqual(
            self.read(hardware("GpuAmd", sensor("GPU Core", 80, l), sensor("D3D 3D", 35, l))).gpu_load_pct, 35
        )
        self.assertEqual(self.read(hardware("GpuAmd", sensor("GPU Core", 80, l))).gpu_load_pct, 80)
        self.assertIsNone(self.read(amd, hardware("GpuNvidia")).gpu_load_pct)
        self.assertEqual(self.read(hardware("GpuIntel", sensor("D3D 3D", 101.2, l))).gpu_load_pct, 100)
        for value in (None, float("nan"), -1, "N/A"):
            self.assertIsNone(self.read(hardware("GpuAmd", sensor("D3D 3D", value, l))).gpu_load_pct)
        self.assertIsNone(self.read(hardware("GpuAmd")).gpu_load_pct)
        reading = self.read(hardware("Cpu", sensor("Package", 40, "Temperature")), amd)
        self.assertEqual(
            (reading.cpu_pkg, reading.gpu, reading.gpu_power_w, reading.error), (40, None, None, "")
        )

    def test_usage_cell(self):
        app = object.__new__(rm.RayApp)
        node = rm.NodeView(ip="100.1.1.1", hostname="PC", alive=True, os_cpu_pct=10)
        for cpu, gpu, text in (
            ("37%", 85, "37/85"),
            ("5%", 0, "5/0"),
            ("100%", 99.6, "100/100"),
            ("5%", None, "5"),
            ("--", 85, "--/85"),
            ("5%", 250, "5"),
            ("5%", float("nan"), "5"),
        ):
            node.gpu_load_pct = gpu
            self.assertEqual(app._node_use_text(node, cpu), text)
        node.gpu_load_pct = 85
        for attr, value in (("alive", False), ("metrics_stale_sec", 30)):
            previous = getattr(node, attr)
            setattr(node, attr, value)
            self.assertEqual(app._node_use_text(node, "5m"), "5m")
            setattr(node, attr, previous)

    def test_disk_cell_with_odd_values(self):
        app = object.__new__(rm.RayApp)
        node = rm.NodeView(ip="100.1.1.1", hostname="PC", alive=True)
        for pct, temp, text in (
            (5, 40, "C   5% 40°"),
            (float("nan"), float("nan"), "C  --% --°"),
            (None, 40, "C  --% 40°"),
            (100, 100, "C 100% 100°"),
        ):
            node.disks = [{"drive": "C:", "present": True, "pct": pct, "temperature_c": temp}]
            self.assertEqual(app._node_disk_text(node), text)

    def test_amd_zero_invalid_and_missing_values(self):
        reading = self.read(hardware("Cpu", sensor("Package", 0), sensor("Package", 40, "Temperature")))
        self.assertEqual(reading.cpu_power_w, 0)
        self.assertIsNone(reading.gpu_power_w)
        for value in (None, float("nan"), float("inf"), -1, "N/A"):
            reading = self.read(hardware("Cpu", sensor("Package", value)))
            self.assertIsNone(reading.cpu_power_w)
            json.dumps(reading.to_dict(), allow_nan=False)

    def test_zero_without_working_cpu_sensors_is_not_a_measurement(self):
        reading = self.read(hardware("Cpu", sensor("Package", 0)))
        self.assertIsNone(reading.cpu_power_w)

    def test_unelevated_cpu_is_unknown_while_gpu_remains_available(self):
        poller = sp.LHMSensorPoller()
        poller._opened = True
        poller._computer = NS(
            Hardware=[
                hardware("Cpu", sensor("Package", 25)),
                hardware("GpuNvidia", sensor("GPU Package", 150)),
            ]
        )
        with mock.patch.object(sp, "_nvidia_smi_temp", return_value=None), mock.patch.object(
            sp, "_cpu_power_access", return_value=False
        ):
            reading = poller.read()
        self.assertIsNone(reading.cpu_power_w)
        self.assertEqual(reading.gpu_power_w, 150)

    def test_multiple_devices_require_complete_package_coverage(self):
        first = hardware("GpuNvidia", sensor("GPU Package", 150))
        second = hardware("GpuNvidia", sensor("GPU Package", 100))
        self.assertEqual(self.read(first, second).gpu_power_w, 250)
        self.assertIsNone(self.read(first, hardware("GpuNvidia")).gpu_power_w)

    def test_server_hides_stalled_sensor_but_keeps_temperature_contract(self):
        reading = sp.TempReading(cpu_pkg=50, cpu_power_w=25, gpu_power_w=100, gpu_load_pct=85, ts=time.time())
        with mock.patch.object(ts.sensor_poller, "last", return_value=reading):
            self.assertEqual(ts.temp_payload()["cpu_power_w"], 25)
            reading.ts -= 15
            self.assertIsNone(ts.temp_payload()["cpu_power_w"])
            self.assertIsNone(ts.temp_payload()["gpu_power_w"])
            self.assertIsNone(ts.temp_payload()["gpu_load_pct"])
            self.assertEqual(ts.temp_payload()["cpu_pkg"], 50)
            reading.ts -= 86400
            self.assertIsNone(ts.temp_payload()["cpu_pkg"])
            reading.ts = time.time()
            reading.error = "sensor unavailable"
            self.assertIsNone(ts.temp_payload()["cpu_power_w"])

    def test_new_old_peer_and_cache_clear(self):
        mon = rm.FleetMonitor({"metrics_enabled": True, "temp_enabled": True}, lambda _: None)
        node = rm.NodeView(ip="100.1.1.1", hostname="PC", alive=True)
        payload = {
            "cpu_power_w": 31.5,
            "gpu_power_w": 0,
            "gpu_load_pct": 7.5,
            "os_cpu_pct": 10,
            "metrics_ts": time.time(),
            "metrics_age_sec": 0,
        }
        response = NS(ok=True, status_code=200, json=lambda: payload, elapsed=NS(total_seconds=lambda: 0.01))
        with mock.patch.object(rm.requests, "get", return_value=response):
            mon._fetch_one_metrics(node, 8866, 3)
            self.assertEqual(node.cpu_power_w, 31.5)
            self.assertEqual(node.gpu_power_w, 0)
            self.assertEqual(node.gpu_load_pct, 7.5)
            del payload["cpu_power_w"]
            del payload["gpu_power_w"], payload["gpu_load_pct"]
            mon._fetch_one_metrics(node, 8866, 3)
            self.assertIsNone(node.cpu_power_w)
            self.assertIsNone(node.gpu_power_w)
            self.assertIsNone(node.gpu_load_pct)
        node.cpu_power_w = 45
        mon._clear_metric_values(node)
        self.assertIsNone(node.cpu_power_w)

    def test_display_missing_offline_and_stale_never_become_zero(self):
        app = object.__new__(rm.RayApp)
        node = rm.NodeView(
            ip="100.1.1.1", hostname="PC", alive=True, cpu_power_w=0, gpu_power_w=150, os_cpu_pct=10
        )
        self.assertEqual(app._node_power_text(node), "  0 / 150")
        for attr, value in (
            ("alive", False),
            ("metrics_stale_sec", 30),
            ("metrics_error", "timeout (stale)"),
            ("temp_error", "sensor failed"),
        ):
            previous = getattr(node, attr)
            setattr(node, attr, value)
            self.assertEqual(app._node_power_text(node), " -- / --")
            setattr(node, attr, previous)
        node.cpu_power_w, node.gpu_power_w = (None, float("nan"))
        self.assertEqual(app._node_power_text(node), " -- / --")

    def test_temperature_cell(self):
        app = object.__new__(rm.RayApp)
        node = rm.NodeView(ip="100.1.1.1", hostname="PC", alive=True, os_cpu_pct=10)
        for cpu, gpu, text in (
            (52, None, "52°"),
            (52, 71, "52/71°"),
            (100, 71, "100/71°"),
            (52, 100, "52/100°"),
            (None, 71, "--/71°"),
            (None, None, "--°"),
            (102, 101, "102/101"),
            (52, 0, "52°"),
            (52, float("nan"), "52°"),
            (9, 9, "9/9°"),
        ):
            node.temp_gpu = gpu
            self.assertEqual(app._node_temp_text(node, cpu), text)
            self.assertLessEqual(len(text), rm.NODE_TEMP_MAX_WIDTH)
        node.temp_gpu = 71
        for attr, value in (
            ("alive", False),
            ("metrics_stale_sec", 30),
            ("metrics_error", "timeout (stale)"),
            ("temp_error", "x"),
        ):
            previous = getattr(node, attr)
            setattr(node, attr, value)
            self.assertEqual(app._node_temp_text(node, 52), "52°" if attr == "alive" else "52/--°")
            node.temp_gpu = None
            self.assertEqual(app._node_temp_text(node, 52), "52°")
            node.temp_gpu = 71
            setattr(node, attr, previous)

    def test_the_table_is_narrower_than_before(self):
        app = object.__new__(rm.RayApp)
        app._node_cols = {}
        disk = {"drive": "C:", "present": True, "pct": 37.7, "active": True, "temperature_c": 43.0}
        nodes = [
            rm.NodeView(
                ip="100.1.1.1",
                hostname="STUDY-PC",
                alive=True,
                os_cpu_pct=7,
                temp_cpu_pkg=52,
                cpu_power_w=2,
                disks=[disk],
            ),
            rm.NodeView(
                ip="100.1.1.2",
                hostname="PC-04",
                alive=True,
                os_cpu_pct=100,
                temp_cpu_pkg=52,
                temp_gpu=71,
                cpu_power_w=126,
                gpu_power_w=186,
                disks=[disk],
            ),
        ]
        app._node_cols = app._node_col_widths(nodes)
        header = app._node_row_header()
        cols = app._node_cols
        old = 3 + cols["name"] + 3 + 9 + 3 + cols["ram"] + 3 + 16 + 3 + 11 + 3 + 4 + 3 + cols["conn"]
        self.assertEqual(len(header), old - 4)
        self.assertIn("| C/G%  Tmp    |", header)
        self.assertIn("| 7     52°    |", app._node_row_line(nodes[0], 52))
        app._node_cols = {}
        app._node_cols = app._node_col_widths(nodes[:1])
        self.assertEqual(app._node_cols["temp"], 3)
        app._node_cols = cols
        pipes = [i for i, c in enumerate(header) if c == "|"]
        for node in nodes:
            row = app._node_row_line(node, 52)
            self.assertEqual([i for i, c in enumerate(row) if c == "|"], pipes)
            self.assertLessEqual(len(row), len(header))
        nodes[1].temp_cpu_pkg = 102
        disk["pct"], nodes[1].gpu_power_w, nodes[1].temp_gpu = (100, 1012, 101)
        app._node_cols = app._node_col_widths(nodes)
        disk["temperature_c"], nodes[1].gpu_load_pct = (100, 100)
        app._node_cols = app._node_col_widths(nodes)
        self.assertEqual(len(app._node_row_header()), old - 1)
        for node, temp in zip(nodes, (52, 102)):
            self.assertEqual(
                [i for i, c in enumerate(app._node_row_line(node, temp)) if c == "|"],
                [i for i, c in enumerate(app._node_row_header()) if c == "|"],
            )
        self.assertIn("| C*100% 100° |", app._node_row_line(nodes[0], 52))
        self.assertIn("| 100/100 102/101 |", app._node_row_line(nodes[1], 102))
        self.assertIn("| 126 /1012 |", app._node_row_line(nodes[1], 102))
        self.assertIn(" 102/101 |", app._node_row_line(nodes[1], 102))

    def test_table_alignment_at_all_digit_widths(self):
        app = object.__new__(rm.RayApp)
        app._node_cols = {}
        node = rm.NodeView(ip="100.1.1.1", hostname="PC", alive=True)
        app._node_cols = app._node_col_widths([node])
        header = app._node_row_header()
        self.assertIn("CPU/GPU W", header)
        self.assertNotIn("Total W", header)
        self.assertNotIn("D/U/s", header)
        self.assertEqual(app._node_cols["power"], 9)
        node.cpu_power_w, node.gpu_power_w = (126, 186)
        self.assertEqual(app._node_power_text(node), "126 / 186")
        for watts in (None, 0, 9, 99.9, 126, 999, 999.9, 9999, 10000, float("inf"), 9):
            node.cpu_power_w = node.gpu_power_w = watts
            app._node_cols = app._node_col_widths([node])
            header = app._node_row_header()
            pipes = [i for i, c in enumerate(header) if c == "|"]
            row = app._node_row_line(node, 52)
            self.assertEqual([i for i, c in enumerate(row) if c == "|"], pipes)
            self.assertRegex(app._node_power_text(node).strip(), "^(?:--|>?\\d+) / ?(?:--|>?\\d+)$")
        self.assertEqual(app._node_cols["power"], 12)


if __name__ == "__main__":
    unittest.main()

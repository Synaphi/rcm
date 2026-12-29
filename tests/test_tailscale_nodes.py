from __future__ import annotations
import _path  # noqa: F401
import subprocess
import unittest
from unittest import mock
import tailscale_nodes as ts


def status_fixture():
    return {
        "BackendState": "Running",
        "Self": {
            "HostName": "OFFICE-PC",
            "DNSName": "office-pc.tailnet.ts.net.",
            "OS": "windows",
            "Online": False,
            "TailscaleIPs": ["100.64.0.11", "fd7a:115c:a1e0::1"],
            "LastSeen": "0001-01-01T00:00:00Z",
        },
        "Peer": {
            "k1": {
                "HostName": "LAPTOP-TS",
                "DNSName": "laptop-ts.tailnet.ts.net.",
                "OS": "windows",
                "Online": True,
                "TailscaleIPs": ["fd7a::2", "100.64.0.12"],
                "LastSeen": "0001-01-01T00:00:00Z",
            },
            "k2": {
                "HostName": "DESKTOP-ABC1234",
                "DNSName": "mini-pc.tailnet.ts.net.",
                "OS": "windows",
                "Online": False,
                "TailscaleIPs": ["100.64.0.16"],
                "LastSeen": "2026-09-06T22:16:29.1Z",
            },
            "k3": {
                "HostName": "linux-box",
                "DNSName": "linux-box.tailnet.ts.net.",
                "OS": "linux",
                "Online": False,
                "TailscaleIPs": ["100.64.0.17"],
            },
            "k4": {"HostName": "noip", "OS": "windows", "TailscaleIPs": []},
        },
    }


class ParseTests(unittest.TestCase):

    def test_default_filter_keeps_windows_and_linux_self_first(self):
        nodes = ts.parse_status(status_fixture())
        self.assertEqual(
            [n["ip"] for n in nodes], ["100.64.0.11", "100.64.0.12", "100.64.0.16", "100.64.0.17"]
        )
        agents = {n["ip"]: n["agent"] for n in nodes}
        self.assertFalse(agents["100.64.0.17"])
        self.assertTrue(agents["100.64.0.12"])
        self.assertTrue(nodes[0]["is_self"])
        self.assertTrue(nodes[0]["online"])
        self.assertEqual(nodes[1]["last_seen"], "")

    def test_filter_windows_only_and_all(self):
        win = [n["ip"] for n in ts.parse_status(status_fixture(), ["windows"])]
        self.assertNotIn("100.64.0.17", win)
        fixture = status_fixture()
        fixture["Peer"]["k5"] = {"HostName": "phone", "OS": "android", "TailscaleIPs": ["100.90.0.9"]}
        self.assertNotIn("100.90.0.9", [n["ip"] for n in ts.parse_status(fixture)])
        self.assertIn("100.90.0.9", [n["ip"] for n in ts.parse_status(fixture, None)])

    def test_admin_name_wins_when_hostname_differs(self):
        nodes = {n["ip"]: n for n in ts.parse_status(status_fixture())}
        self.assertEqual(nodes["100.64.0.16"]["ts_name"], "mini-pc")
        self.assertEqual(nodes["100.64.0.12"]["ts_name"], "LAPTOP-TS")
        self.assertEqual(nodes["100.64.0.16"]["last_seen"], "2026-09-06T22:16:29.1Z")

    def test_bad_payload_raises(self):
        with self.assertRaises(ValueError):
            ts.parse_status([])


class OverrideTests(unittest.TestCase):

    def test_overrides_rename_rdp_and_hide(self):
        nodes = ts.apply_overrides(
            ts.parse_status(status_fixture()),
            {
                "100.64.0.12": {"name": "Laptop", "rdp_user": "LAPTOP-TS\\user"},
                "100.64.0.16": {"hidden": True},
                "100.64.0.11": {"rdp_port": "99999"},
            },
        )
        by_ip = {n["ip"]: n for n in nodes}
        self.assertNotIn("100.64.0.16", by_ip)
        self.assertEqual(by_ip["100.64.0.12"]["name"], "Laptop")
        self.assertEqual(by_ip["100.64.0.12"]["rdp_user"], "LAPTOP-TS\\user")
        self.assertEqual(by_ip["100.64.0.11"]["rdp_port"], 3389)
        self.assertEqual(by_ip["100.64.0.11"]["name"], "OFFICE-PC")

    def test_legacy_nodes_seed_overrides(self):
        seeded = ts.overrides_from_legacy_nodes(
            [
                {"name": "Laptop", "ip": "100.64.0.12", "rdp_user": "LAPTOP-TS\\user", "rdp_port": 3389},
                {"name": "100.1.1.1", "ip": "100.1.1.1"},
                {"name": "STUDY-PC", "ip": "100.64.0.15", "rdp_port": 3390},
                "junk",
            ]
        )
        self.assertEqual(
            seeded,
            {
                "100.64.0.12": {"name": "Laptop", "rdp_user": "LAPTOP-TS\\user"},
                "100.64.0.15": {"name": "STUDY-PC", "rdp_port": 3390},
            },
        )


class ReaderTests(unittest.TestCase):

    def test_timeout_kills_child_with_bounded_wait(self):
        proc = mock.Mock()
        proc.communicate.side_effect = [
            subprocess.TimeoutExpired("tailscale", 1),
            subprocess.TimeoutExpired("tailscale", 2),
        ]
        with mock.patch.object(ts.subprocess, "Popen", return_value=proc) as popen:
            with self.assertRaises(TimeoutError):
                ts.read_status_json("tailscale.exe", timeout=1)
        self.assertIs(popen.call_args.kwargs["stdin"], subprocess.DEVNULL)
        proc.kill.assert_called_once()
        self.assertEqual(proc.communicate.call_args.kwargs["timeout"], 2.0)

    def test_missing_cli(self):
        with mock.patch.object(ts, "find_tailscale_exe", return_value=None):
            with self.assertRaises(FileNotFoundError):
                ts.read_status_json()


class InventoryTests(unittest.TestCase):

    def test_failed_poll_keeps_last_good_list(self):
        payloads = [status_fixture(), RuntimeError("down")]

        def reader():
            item = payloads.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        inv = ts.TailscaleInventory(lambda *_: None, reader=reader)
        self.assertTrue(inv.poll_once())
        good = list(inv.nodes)
        self.assertTrue(inv.poll_once())
        self.assertEqual(inv.nodes, good)
        self.assertIn("down", inv.error)

    def test_empty_or_stopped_tailnet_keeps_last_good_list(self):
        empty = {"BackendState": "Running", "Self": {}, "Peer": {}}
        stopped = dict(status_fixture(), BackendState="Stopped")
        payloads = [status_fixture(), empty, stopped]
        inv = ts.TailscaleInventory(lambda *_: None, reader=lambda: payloads.pop(0))
        inv.poll_once()
        good = list(inv.nodes)
        inv.poll_once()
        self.assertEqual(inv.nodes, good)
        self.assertIn("no devices", inv.error)
        inv.poll_once()
        self.assertEqual(inv.nodes, good)
        self.assertIn("Stopped", inv.error)

    def test_stopped_inventory_does_not_report(self):
        calls = []
        inv = ts.TailscaleInventory(lambda *a: calls.append(a), reader=status_fixture)
        inv.stop()
        inv.run()
        self.assertEqual(calls, [])

    def test_unchanged_poll_reports_no_change(self):
        inv = ts.TailscaleInventory(lambda *_: None, reader=status_fixture)
        self.assertTrue(inv.poll_once())
        self.assertFalse(inv.poll_once())

    def test_thread_starts_and_stops(self):
        seen = []
        inv = ts.TailscaleInventory(
            lambda nodes, err: seen.append(len(nodes)), reader=status_fixture, interval=5
        )
        inv.start()
        for _ in range(50):
            if seen:
                break
            import time

            time.sleep(0.02)
        inv.stop()
        inv.join(timeout=2)
        self.assertFalse(inv.is_alive())
        self.assertEqual(seen, [4])


if __name__ == "__main__":
    unittest.main()

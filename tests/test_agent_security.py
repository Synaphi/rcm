"""Who may talk to the agent, and what it gives away."""

import contextlib
import http.client
import json
import socket
import unittest

import _path  # noqa: F401
import agent_api
import app_paths
import remote_tasks
import setup_apps
import temps_server as ts


class Recorder:
    """Stands in for AppsMonitor and TaskRunner: remembers what it was asked to start."""

    def __init__(self):
        self.started = []

    def start_job(self, app_id, op):
        self.started.append((op, app_id))
        return {"accepted": True}

    def start(self, task_id, requested_by=""):
        self.started.append(("run", task_id))
        return {"accepted": True}

    def stop(self, run_id, requested_by=""):
        self.started.append(("stop", run_id))
        return {"accepted": True}


@contextlib.contextmanager
def agent(**options):
    server = ts.TempsServer(port=0, bind="127.0.0.1", **options)
    server.start()
    assert server.wait_ready(timeout=10), server.error
    try:
        yield server._server.server_address[1], server
    finally:
        server.stop()
        server.join(timeout=10)


def ask(port, path, method="GET", headers=None, body=None):
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        link.request(method, path, body=body, headers=headers or {})
        answer = link.getresponse()
        return answer.status, dict(answer.getheaders()), json.loads(answer.read() or b"{}")
    finally:
        link.close()


class WhoMayConnect(unittest.TestCase):
    def test_only_this_pc_and_tailscale(self):
        yes = [
            ("127.0.0.1", "127.0.0.1"),
            ("::1", "::1"),
            ("::ffff:127.0.0.1", "::ffff:127.0.0.1"),
            ("100.101.102.103", "100.64.0.1"),
            ("fd7a:115c:a1e0::5", "fd7a:115c:a1e0::9"),
        ]
        no = [
            ("192.168.0.20", "192.168.0.10"),
            ("10.0.0.2", "10.0.0.1"),
            ("8.8.8.8", "100.64.0.1"),
            ("100.63.255.255", "100.64.0.1"),
            ("100.128.0.1", "100.64.0.1"),
            ("100.101.102.103", "192.168.0.10"),  # a Tailscale-looking sender on the LAN side
            ("127.0.0.1", "192.168.0.10"),
            ("fe80::1%4", "fe80::2%4"),
            ("", "127.0.0.1"),
            ("junk", "junk"),
        ]
        for pair in yes:
            self.assertTrue(ts.connection_allowed(*pair), pair)
        for pair in no:
            self.assertFalse(ts.connection_allowed(*pair), pair)

    def test_a_lan_connection_is_dropped_unanswered(self):
        own = [a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
        lan = next((a for a in own if a.startswith(("192.168.", "10.", "172."))), None)
        if lan is None:
            self.skipTest("no private LAN address on this PC")
        server = ts._AgentServer((lan, 0), ts._TempsHandler)
        import threading

        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with socket.create_connection((lan, server.server_address[1]), timeout=5) as link:
                link.settimeout(5)
                try:
                    link.sendall(b"GET /ping HTTP/1.0\r\n\r\n")
                    got = link.recv(100)
                except ConnectionError:
                    got = b""
            self.assertEqual(got, b"")
        finally:
            server.shutdown()
            server.server_close()


class WhatItAnswers(unittest.TestCase):
    def test_every_get_checks_the_host_header(self):
        with agent() as (port, _server):
            for path in (
                "/",
                "/temps",
                "/metrics",
                "/health",
                "/ping",
                "/agent",
                "/apps",
                "/tasks",
                "/alerts",
            ):
                status, _headers, answer = ask(port, path, headers={"Host": "attacker.example.com"})
                self.assertEqual((status, answer.get("reason")), (403, "host_header"), path)

    def test_removed_features_have_no_endpoint(self):
        with agent() as (port, _server):
            for path in (
                "/browsers",
                "/browsers/fleet",
                "/whoami",
                "/weblogin/list",
                "/weblogin/sync",
                "/browser/open",
                "/browser/debug/start",
                "/usage",
                "/nas-share",
                "/self-update",
                "/rdp-password",
            ):
                self.assertEqual(ask(port, path)[0], 404, path)
                self.assertEqual(ask(port, path, "POST", {}, b"{}")[0], 404, path)
        listed = {e["path"] for e in agent_api.ENDPOINTS + agent_api.ACTIONS}
        self.assertEqual(
            listed,
            {
                "/agent",
                "/health",
                "/metrics",
                "/temps",
                "/apps",
                "/apps/fleet",
                "/tasks",
                "/tasks/fleet",
                "/alerts",
                "/alerts/fleet",
                "/apps/install",
                "/apps/uninstall",
                "/tasks/run",
                "/tasks/stop",
            },
        )

    def test_paths_and_process_ids_stay_on_this_pc(self):
        original = ts._TempsHandler._local_client
        with agent(health_provider=lambda: {"local_ip": "100.64.0.1"}) as (port, _server):
            self.assertIn("binary", ask(port, "/health")[2])
            ts._TempsHandler._local_client = lambda self: False
            try:
                status, headers, far = ask(port, "/health")
            finally:
                ts._TempsHandler._local_client = original
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Server", "").strip(), "RCM")
        for key in ("binary", "pid", "sha256", "local_ip"):
            self.assertNotIn(key, far)

    def test_script_output_stays_with_this_pc_and_its_controllers(self):
        class Tasks:
            def catalog(self):
                return {"ok": True, "runs": [{"run_id": "1", "log_tail": "secret", "requested_by": "x"}]}

        original = ts._TempsHandler._local_client
        with agent(task_runner=Tasks()) as (port, server):
            self.assertIn("secret", json.dumps(ask(port, "/tasks")[2]))
            self.assertIn("controller_ips", ask(port, "/agent")[2])
            ts._TempsHandler._local_client = lambda self: False
            try:
                self.assertNotIn("secret", json.dumps(ask(port, "/tasks")[2]))
                self.assertNotIn("controller_ips", ask(port, "/agent")[2])
                server._server.control_allowed_hosts = {"127.0.0.1"}
                self.assertIn("secret", json.dumps(ask(port, "/tasks")[2]))
            finally:
                ts._TempsHandler._local_client = original

    def test_a_request_without_a_host_is_refused(self):
        with agent() as (port, _server), socket.create_connection(("127.0.0.1", port), timeout=5) as link:
            link.sendall(b"GET /metrics HTTP/1.0\r\n\r\n")
            self.assertIn(b" 403 ", link.recv(200).split(b"\r\n", 1)[0] + b" ")


class WhoMayChangeThings(unittest.TestCase):
    CALLS = (
        ("/apps/install", "apps-v1", {"id": "x"}),
        ("/apps/uninstall", "apps-v1", {"id": "x"}),
        ("/tasks/run", "tasks-v1", {"id": "x"}),
        ("/tasks/stop", "tasks-v1", {"run_id": "x"}),
    )

    def call(self, port, path, header, body, **extra):
        headers = {"X-RCM-Control": header, "Content-Type": "application/json"} | extra
        return ask(port, path, "POST", {k: v for k, v in headers.items() if v is not None}, json.dumps(body))[
            0
        ]

    def test_gate(self):
        apps, tasks = Recorder(), Recorder()
        original = ts._TempsHandler._local_client
        with agent(apps_monitor=apps, task_runner=tasks) as (port, server):
            for path, header, body in self.CALLS:  # a program on this PC, empty controller_ips
                self.assertEqual(self.call(port, path, header, body), 403, path)
            server._server.control_allowed_hosts = {"127.0.0.1"}
            for path, header, body in self.CALLS:
                self.assertEqual(
                    self.call(port, path, header, body, Origin="https://evil.example"), 403, path
                )
                self.assertEqual(self.call(port, path, header, body, Origin=""), 403, path)
                self.assertEqual(self.call(port, path, header, body, Host="evil.example.com"), 403, path)
                self.assertEqual(self.call(port, path, "wrong", body), 403, path)
                self.assertEqual(self.call(port, path, header, body | {"path": "C:\\x.ps1"}), 400, path)
            ts._TempsHandler._local_client = lambda self: False
            server._server.control_allowed_hosts = set()
            try:
                for path, header, body in self.CALLS:  # another PC, empty controller_ips
                    self.assertEqual(self.call(port, path, header, body), 403, path)
                self.assertEqual(apps.started + tasks.started, [])
                server._server.control_allowed_hosts = {"127.0.0.1"}
                for path, header, body in self.CALLS:  # another PC the owner listed
                    self.assertEqual(self.call(port, path, header, body), 202, path)
            finally:
                ts._TempsHandler._local_client = original
        self.assertEqual(apps.started, [("install", "x"), ("uninstall", "x")])
        self.assertEqual(tasks.started, [("run", "x"), ("stop", "x")])


class WhatMayRun(unittest.TestCase):
    def test_scripts_only_below_program_files(self):
        top = app_paths.INSTALL_DIR
        for good in (top + r"\tasks\a.ps1", top.lower() + "/a.PS1"):
            self.assertEqual(app_paths.script_problem(good), "", good)
        for bad in (
            "",
            r"C:\Users\Public\a.ps1",
            top + r"\..\a.ps1",
            top + r"\tasks\..\..\x\a.ps1",
            top + r"\a.exe",
            top + r"2\a.ps1",
            top + r"\a.ps1:stream.ps1",
            r"\\server\share\a.ps1",
            top + "\\. .\\a.ps1",
            top + "\\a\n.ps1",
        ):
            self.assertNotEqual(app_paths.script_problem(bad), "", bad)

    def test_item_lists_come_from_one_place(self):
        self.assertEqual(setup_apps.APPS_PATH, app_paths.INSTALL_DIR + r"\apps.json")
        self.assertEqual(remote_tasks.TASKS_PATH, app_paths.INSTALL_DIR + r"\tasks.json")
        apps, source, _problems = setup_apps.load_apps(r"C:\no such folder\apps.json")
        self.assertEqual((source, [a["id"] for a in apps][:1]), ("builtin", ["rcm-autostart"]))
        self.assertEqual(remote_tasks.load_tasks(r"C:\no such folder\tasks.json")[:2], ([], "none"))


if __name__ == "__main__":
    unittest.main()

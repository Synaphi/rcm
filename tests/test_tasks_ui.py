from __future__ import annotations
import _path  # noqa: F401
import gc
import json
import threading
import time
import tkinter as tk
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock
import tasks_ui


def rows(state="running"):
    return [
        {
            "name": "ME",
            "ip": "100.0.0.1",
            "is_self": True,
            "state": "ok",
            "data": {
                "runs": [
                    {
                        "run_id": "ME-1",
                        "task": "a",
                        "label": "Old one",
                        "state": "failed",
                        "exit_code": 3,
                        "started": 50.0,
                        "finished": 60.0,
                    }
                ]
            },
        },
        {
            "name": "PEER",
            "ip": "100.0.0.2",
            "is_self": False,
            "state": "ok",
            "data": {
                "runs": [
                    {
                        "run_id": "P-1",
                        "task": "b",
                        "label": "Survey",
                        "state": state,
                        "started": time.time() - 65,
                        "finished": None,
                        "requested_by": "100.0.0.1 Claude",
                    }
                ]
            },
        },
        {"name": "QUIET", "ip": "100.0.0.3", "state": "unreachable", "data": {}},
        {"name": "OFF", "ip": "100.0.0.4", "state": "offline", "data": None},
    ]


class WindowTests(unittest.TestCase):

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(gc.collect)
        self.addCleanup(self.root.destroy)
        self.state = "running"
        self.stopped = []

        def stop(row, run_id):
            self.stopped.append((row["name"], run_id))
            return self.answer

        self.answer = {"accepted": True}
        self.win = tasks_ui.TasksWindow(self.root, lambda: rows(self.state), stop)
        self.addCleanup(lambda: self.win._closed or self.win.close())
        self.pump(lambda: self.win._runs)

    def pump(self, ready):
        deadline = time.monotonic() + 10
        while not ready():
            self.root.update()
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)

    def test_running_first_and_only_a_running_task_can_be_stopped(self):
        items = self.win.tree.get_children()
        self.assertEqual([self.win.tree.item(i, "text") for i in items], ["PEER", "ME"])
        self.assertEqual(self.win.tree.item(items[0], "values")[1], "running")
        self.assertRegex(self.win.tree.item(items[0], "values")[3], "^1:0\\d$")
        self.assertEqual(self.win.tree.item(items[1], "values")[1], "failed (3)")
        self.assertIn("1 running", self.win.status_label["text"])
        self.assertIn("QUIET", self.win.status_label["text"])
        self.assertEqual(self.win.stop_button["state"], "disabled")
        self.win.tree.selection_set(items[1])
        self.root.update()
        self.assertEqual(self.win.stop_button["state"], "disabled")
        self.win.tree.selection_set(items[0])
        self.root.update()
        self.assertEqual(self.win.stop_button["state"], "normal")
        with mock.patch.object(tasks_ui.messagebox, "askyesno", return_value=False):
            self.win.stop_selected()
        self.assertEqual(self.stopped, [])
        with mock.patch.object(tasks_ui.messagebox, "askyesno", return_value=True):
            self.win.stop_selected()
        self.pump(lambda: "Stopping" in self.win.status_label["text"])
        self.assertEqual(self.stopped, [("PEER", "P-1")])
        self.assertEqual(self.win.stop_button["state"], "disabled")
        self.state = "stopped"
        self.pump(lambda: self.win._runs["100.0.0.2|P-1"]["run"]["state"] == "stopped")
        self.assertEqual(self.win.tree.selection(), ("100.0.0.2|P-1",))
        self.assertEqual(self.win.stop_button["state"], "disabled")

    def test_one_odd_answer_does_not_end_the_window(self):
        good = self.win.fetch
        self.win.fetch = lambda: [
            {
                "state": "ok",
                "data": {
                    "runs": [
                        {"run_id": "x", "started": "soon", "state": "running"},
                        {"run_id": ["y"]},
                        {"run_id": "z", "started": 1e300},
                    ]
                },
            }
        ]
        self.win._next_refresh = 0
        self.pump(lambda: len(self.win._runs) == 2)
        self.win.fetch = lambda: 5
        self.win._next_refresh = 0
        self.pump(lambda: "Could not show" in self.win.status_label["text"])
        self.win.fetch = good
        self.win._next_refresh = 0
        self.pump(lambda: "1 running" in self.win.status_label["text"])

    def test_a_refusal_is_explained(self):
        self.answer = {"accepted": False, "reason": "forbidden"}
        self.win.tree.selection_set(self.win.tree.get_children()[0])
        with mock.patch.object(tasks_ui.messagebox, "askyesno", return_value=True), mock.patch.object(
            tasks_ui.messagebox, "showwarning"
        ) as warned:
            self.win.stop_selected()
            self.pump(lambda: warned.called)
        self.assertIn("controller list", warned.call_args[0][1])
        self.pump(lambda: self.win.stop_button["state"] == "normal")


class StopRequestTests(unittest.TestCase):

    def test_this_pc_and_peers(self):
        runner = mock.Mock()
        runner.stop.return_value = {"accepted": True}
        self.assertTrue(tasks_ui.stop_run({"is_self": True}, "r", runner)["accepted"])
        got = []
        codes = [202, 409, 403, 404]

        class Handler(BaseHTTPRequestHandler):

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                got.append((self.path, self.headers["X-RCM-Control"], body))
                code = codes.pop(0)
                data = json.dumps(
                    {"accepted": code == 202, "reason": {409: "not-running", 403: "forbidden"}.get(code)}
                ).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_a):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        peer = {"ip": "127.0.0.1", "is_self": False}
        answers = [tasks_ui.stop_run(peer, "r1", runner, server.server_port) for _ in range(4)]
        self.assertTrue(answers[0]["accepted"])
        self.assertEqual([a["reason"] for a in answers[1:]], ["not-running", "forbidden", "unsupported"])
        self.assertEqual(got[0], ("/tasks/stop", "tasks-v1", {"run_id": "r1", "requested_by": "RCM window"}))


if __name__ == "__main__":
    unittest.main(verbosity=1)

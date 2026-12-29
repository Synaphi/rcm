"""The Remote Tasks window."""

from __future__ import annotations
import json
import fleet_query
import queue
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
from tkinter import font as tkfont
from tkinter import messagebox, ttk

GRAY = "#c0c0c0"
REFRESH_MS = 5000
_REASONS = {
    "not-running": "That task had already ended.",
    "unknown-run": "That PC does not know this run any more (RCM restarted?).",
    "forbidden": "That PC does not take orders from this PC (controller list).",
    "unsupported": "That PC's RCM is older and cannot stop tasks. Update it first.",
    "unreachable": "That PC did not answer.",
}


def stop_run(row: dict, run_id: str, runner, port: int = 8866, timeout: float = 10.0) -> dict:
    if row.get("is_self"):
        return runner.stop(run_id, requested_by="RCM window")
    request = urllib.request.Request(
        f"http://{row.get('ip')}:{int(port)}/tasks/stop",
        method="POST",
        data=json.dumps({"run_id": run_id, "requested_by": "RCM window"}).encode(),
        headers={"X-RCM-Control": "tasks-v1", "Content-Type": "application/json"},
    )
    try:
        with fleet_query.open_direct(request, timeout=timeout) as resp:
            answer = json.loads(resp.read(65536))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {"accepted": False, "reason": "unsupported"}
        try:
            answer = json.loads(exc.read(65536))
        except Exception:
            answer = {"reason": f"HTTP {exc.code}"}
    except Exception as exc:
        return {"accepted": False, "reason": "unreachable", "detail": f"{type(exc).__name__}: {exc}"[:200]}
    return answer if isinstance(answer, dict) else {"accepted": False, "reason": "bad answer"}


def reason_text(result: dict) -> str:
    reason = str(result.get("reason") or "failed")
    detail = str(result.get("detail") or "")
    return _REASONS.get(reason, reason) + (f" ({detail})" if detail else "")


def _number(value) -> float:
    ok = isinstance(value, (int, float)) and 0 <= value < 32503680000
    return float(value) if ok else 0.0


def run_rows(rows: list[dict]) -> list[dict]:
    out = []
    for row in rows or []:
        data = row.get("data")
        if row.get("state") != "ok" or not isinstance(data, dict):
            continue
        for run in data.get("runs") or []:
            if isinstance(run, dict) and run.get("run_id") and isinstance(run["run_id"], str):
                out.append({"row": row, "run": run})
    out.sort(key=lambda r: (r["run"].get("state") != "running", -_number(r["run"].get("started"))))
    return out


class TasksWindow(tk.Toplevel):

    def __init__(self, parent, fetch, stop):
        super().__init__(parent, bg=GRAY)
        self.fetch, self.stop_fn = (fetch, stop)
        self.title("RCM - Remote Tasks")
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self._closed = False
        self._reading = False
        self._stopping: set[str] = set()
        self._results: queue.Queue = queue.Queue()
        self._runs: dict[str, dict] = {}
        self._next_refresh = 0.0
        self._build()
        self.refresh()
        self.update_idletasks()
        self.geometry(
            f"{min(max(760, self.winfo_reqwidth()), self.winfo_screenwidth() - 40)}x{min(max(340, self.winfo_reqheight()), self.winfo_screenheight() - 90)}"
        )
        self.minsize(min(520, self.winfo_screenwidth() - 40), 240)
        self._poll_job = self.after(50, self._poll)

    def _build(self):
        footer = tk.Frame(self, bg=GRAY)
        footer.pack(side="bottom", fill="x", padx=10, pady=8)
        tk.Button(footer, text="Close", width=10, command=self.close).pack(side="right")
        tk.Button(footer, text="Refresh", width=10, command=self.refresh).pack(side="left")
        self.stop_button = tk.Button(
            footer, text="Stop", width=10, command=self.stop_selected, state="disabled"
        )
        self.stop_button.pack(side="left", padx=(6, 0))
        self.status_label = tk.Label(self, text="", bg=GRAY, anchor="w", justify="left")
        self.status_label.pack(side="bottom", fill="x", padx=10)
        self.status_label.bind(
            "<Configure>", lambda e: self.status_label.configure(wraplength=max(150, e.width))
        )
        intro = tk.Label(
            self,
            text="Scripts started through RCM on every online PC. Stop ends the selected running script and what it started, nothing else on that PC.",
            bg=GRAY,
            anchor="w",
            justify="left",
        )
        intro.pack(fill="x", padx=10, pady=(8, 4))
        intro.bind("<Configure>", lambda e: intro.configure(wraplength=max(150, e.width)))
        font_name = (
            self.master._font_name("default") if hasattr(self.master, "_font_name") else "TkDefaultFont"
        )
        font = tkfont.nametofont(font_name, root=self)
        style = ttk.Style(self)
        style.configure("RCMTasks.Treeview", font=font_name, rowheight=font.metrics("linespace") + 8)
        style.configure("RCMTasks.Treeview.Heading", font=font_name)
        wrap = tk.Frame(self, bg=GRAY)
        wrap.pack(fill="both", expand=True, padx=10)
        cols = ("task", "state", "started", "took", "by")
        self.tree = ttk.Treeview(wrap, style="RCMTasks.Treeview", columns=cols, height=9, selectmode="browse")
        bar = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.heading("#0", text="PC")
        self.tree.column("#0", width=100)
        for col, text, width in (
            ("task", "Task", 240),
            ("state", "State", 110),
            ("started", "Started", 95),
            ("took", "Time", 70),
            ("by", "Requested by", 210),
        ):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._update_button())

    def _work(self, work, then):

        def worker():
            try:
                result = work()
            except Exception as exc:
                result = exc
            self._results.put((then, result))

        threading.Thread(target=worker, daemon=True, name="TasksUI").start()

    def _poll(self):
        if self._closed:
            return
        try:
            while True:
                then, result = self._results.get_nowait()
                try:
                    then(result)
                except Exception as exc:
                    if self._closed:
                        return
                    self.status_label.configure(text=f"Could not show: {type(exc).__name__}: {exc}")
                if self._closed:
                    return
                self._update_button()
        except queue.Empty:
            pass
        if not self._reading and time.monotonic() >= self._next_refresh:
            self.refresh()
        self._poll_job = self.after(150, self._poll)

    def refresh(self):
        if not self._reading:
            self._reading = True
            self._work(self.fetch, self._show)

    def _show(self, rows):
        self._reading = False
        self._next_refresh = time.monotonic() + REFRESH_MS / 1000
        if isinstance(rows, Exception):
            self.status_label.configure(text=f"Could not read: {type(rows).__name__}: {rows}")
            return
        chosen = self.tree.selection()
        top = self.tree.yview()[0]
        self.tree.delete(*self.tree.get_children())
        self._runs = {}
        now = time.time()
        for item in run_rows(rows):
            row, run = (item["row"], item["run"])
            iid = f"{row.get('ip')}|{run['run_id']}"
            if iid in self._runs:
                continue
            self._runs[iid] = item
            started = _number(run.get("started"))
            state = str(run.get("state") or "")
            if state == "running" and run.get("stop_requested_by"):
                state = "stopping"
            elif state == "failed":
                state = f"failed ({run.get('exit_code')})"
            took = max(0.0, (_number(run.get("finished")) or now) - started)
            self.tree.insert(
                "",
                "end",
                iid=iid,
                text=row.get("name") or "",
                values=(
                    run.get("label") or run.get("task") or "",
                    state,
                    time.strftime("%m-%d %H:%M", time.localtime(started)),
                    f"{int(took // 60)}:{int(took % 60):02d}",
                    run.get("requested_by") or "",
                ),
            )
        self._stopping &= {i for i, item in self._runs.items() if item["run"].get("state") == "running"}
        self.tree.selection_set([i for i in chosen if i in self._runs])
        self.tree.yview_moveto(top)
        running = sum((1 for i in self._runs.values() if i["run"].get("state") == "running"))
        silent = [str(r.get("name")) for r in rows if r.get("state") in ("unreachable", "unsupported")]
        self.status_label.configure(
            text=f"{running} running" + (f"; no answer: {', '.join(silent)}" if silent else "")
        )

    def _selected(self):
        chosen = self.tree.selection()
        return self._runs.get(chosen[0]) if chosen else None

    def _can_stop(self) -> bool:
        item = self._selected()
        return (
            item is not None
            and item["run"].get("state") == "running"
            and (not item["run"].get("stop_requested_by"))
            and (self.tree.selection()[0] not in self._stopping)
        )

    def _update_button(self):
        self.stop_button.configure(state="normal" if self._can_stop() else "disabled")

    def stop_selected(self):
        if not self._can_stop():
            return
        item, iid = (self._selected(), self.tree.selection()[0])
        row, run = (item["row"], item["run"])
        name = f"{run.get('label') or run.get('task')} on {row.get('name')}"
        if not messagebox.askyesno(
            "Stop task", f"Stop {name}?\n\nWhat it has done so far stays as it is.", parent=self
        ):
            return
        self._stopping.add(iid)
        self._update_button()

        def done(result):
            if isinstance(result, Exception):
                result = {"reason": f"{type(result).__name__}: {result}"}
            if result.get("accepted") is True:
                self._next_refresh = time.monotonic() + 1.0
                self.status_label.configure(text=f"Stopping {name}...")
            else:
                self._stopping.discard(iid)
                messagebox.showwarning("Stop task", reason_text(result), parent=self)

        self._work(lambda: self.stop_fn(row, run["run_id"]), done)

    def close(self):
        self._closed = True
        try:
            self.after_cancel(self._poll_job)
        except Exception:
            pass
        self.destroy()

"""Runs PowerShell scripts an administrator registered in tasks.json."""

from __future__ import annotations
import ctypes
import json
import os
import socket
import subprocess
import threading
import time
from typing import Callable, Optional
import app_paths
import setup_apps

SCHEMA = 1
TASKS_PATH = os.path.join(app_paths.INSTALL_DIR, "tasks.json")
DEFAULT_TIMEOUT_SEC = 600
MAX_TIMEOUT_SEC = 3600
MAX_RUNNING = 2
HISTORY = 20
TAIL_CHARS = 4000
CREATE_SUSPENDED = 4
_ID_RE = setup_apps._ID_RE


def _text(value) -> str:
    return str(value or "").strip()


def log_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "RayClusterManager", "tasks.log")


def validate_task(item) -> tuple[Optional[dict], str]:
    if not isinstance(item, dict):
        return (None, "item is not an object")
    task_id = _text(item.get("id"))
    if not _ID_RE.fullmatch(task_id):
        return (None, f"bad id {task_id!r}")
    problem = setup_apps._ps1_problem(item)
    if problem:
        return (None, f"{task_id}: {problem}")
    try:
        timeout = int(item.get("timeout_sec") or DEFAULT_TIMEOUT_SEC)
    except (TypeError, ValueError):
        return (None, f"{task_id}: timeout_sec must be a whole number")
    if not 10 <= timeout <= MAX_TIMEOUT_SEC:
        return (None, f"{task_id}: timeout_sec must be 10..{MAX_TIMEOUT_SEC}")
    return (
        {
            "id": task_id,
            "label": _text(item.get("label")) or task_id,
            "description": _text(item.get("description"))[:500],
            "path": _text(item.get("path")),
            "args": list(item.get("args") or []),
            "timeout_sec": timeout,
        },
        "",
    )


def parse_tasks(data) -> tuple[list[dict], list[str]]:
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        raise ValueError("tasks.json must be an object with a 'tasks' list")
    tasks, problems, seen = ([], [], set())
    for item in data["tasks"]:
        task, problem = validate_task(item)
        if task is None:
            problems.append(problem)
        elif task["id"] in seen:
            problems.append(f"duplicate id {task['id']}")
        else:
            seen.add(task["id"])
            tasks.append(task)
    return (tasks, problems)


def load_tasks(path: str = TASKS_PATH) -> tuple[list[dict], str, list[str]]:
    """(tasks, 'file' or 'none', problems). Only the administrator's file counts."""
    problems: list[str] = []
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            tasks, problems = parse_tasks(json.load(f))
        return (tasks, "file", problems)
    except FileNotFoundError:
        problems.append(f"tasks.json not found: {path}")
    except Exception as exc:
        problems.append(f"tasks.json unreadable: {type(exc).__name__}: {exc}"[:200])
    return ([], "none", problems)


def _append_log(text: str) -> None:
    try:
        path = log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > 512 * 1024:
            os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        pass


class _JobAccounting(ctypes.Structure):
    _fields_ = [
        ("times", ctypes.c_int64 * 4),
        ("faults", ctypes.c_uint32),
        ("total", ctypes.c_uint32),
        ("active", ctypes.c_uint32),
        ("terminated", ctypes.c_uint32),
    ]


class _Job:

    def __init__(self):
        self._k = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k.CreateJobObjectW.restype = ctypes.c_void_p
        self._k.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        self._k.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self._k.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        self._k.QueryInformationJobObject.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
        ]
        self._k.CloseHandle.argtypes = [ctypes.c_void_p]
        self._resume = ctypes.WinDLL("ntdll").NtResumeProcess
        self._resume.argtypes = [ctypes.c_void_p]
        self._handle = self._k.CreateJobObjectW(None, None)
        if not self._handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def add(self, proc) -> None:
        if not self._k.AssignProcessToJobObject(self._handle, int(proc._handle)):
            raise ctypes.WinError(ctypes.get_last_error())

    def resume(self, proc) -> None:
        if self._resume(int(proc._handle)) != 0:
            raise OSError("the task process could not be resumed")

    def kill(self) -> bool:
        info = _JobAccounting()
        if self._k.QueryInformationJobObject(
            self._handle, 1, ctypes.byref(info), ctypes.sizeof(info), None
        ) and (not info.active):
            return False
        if not self._k.TerminateJobObject(self._handle, 1):
            raise ctypes.WinError(ctypes.get_last_error())
        return True

    def close(self) -> None:
        if self._handle:
            self._k.CloseHandle(self._handle)
            self._handle = None


class Stopper:

    def __init__(self):
        self._lock = threading.Lock()
        self._kill = None
        self._ended = False
        self.cause = ""

    def attach(self, kill) -> bool:
        with self._lock:
            self._kill = kill
            return not self.cause

    def detach(self) -> None:
        with self._lock:
            self._kill, self._ended = (None, True)

    def end(self, cause: str) -> bool:
        with self._lock:
            if self._ended or self.cause:
                return self.cause == cause == "stopped"
            if self._kill is not None and (not self._kill()):
                return False
            self.cause = cause
            return True


def run_process(args: list[str], timeout: float, stopper: Stopper) -> tuple[Optional[int], str]:
    job = proc = None
    out = err = b""
    try:
        job = _Job()
        proc = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=setup_apps.CREATE_NO_WINDOW | CREATE_SUSPENDED,
        )
        try:
            job.add(proc)
            if stopper.attach(job.kill):
                job.resume(proc)
            else:
                proc.kill()
        except BaseException:
            proc.kill()
            raise
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            if proc.poll() is not None and (not stopper.cause):
                return (proc.returncode, "(output held by a program it started)")
            try:
                stopper.end("timeout")
            except OSError:
                proc.kill()
            try:
                out, err = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            stopper.cause = stopper.cause or "timeout"
        except BaseException:
            job.kill()
            raise
    finally:
        stopper.detach()
        if job is not None:
            job.close()
    text = setup_apps._decode(out or b"")
    if err:
        text = (text + "\n" if text else "") + setup_apps._decode(err)
    if stopper.cause == "timeout":
        return (124, f"timed out after {timeout:g}s\n" + text)
    return (proc.returncode, text)


class TaskRunner:

    def __init__(
        self,
        tasks_path: str = TASKS_PATH,
        log: Optional[Callable[[str], None]] = None,
        runner=None,
        version: str = "",
    ):
        self.tasks_path = tasks_path
        self.log = log or (lambda _msg: None)
        self.runner = runner or run_process
        self.version = version
        self.on_failure: Optional[Callable[[str, object, str], None]] = None
        self.runs: list[dict] = []
        self._lock = threading.Lock()
        self._stoppers: dict[str, Stopper] = {}
        self._seq = 0

    def recent(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.runs]

    def catalog(self) -> dict:
        tasks, source, problems = load_tasks(self.tasks_path)
        runs = self.recent()
        running = {r["task"] for r in runs if r["state"] == "running"}
        return {
            "ok": True,
            "host": socket.gethostname(),
            "version": self.version,
            "source": source,
            "problems": problems,
            "tasks": [
                {
                    "id": t["id"],
                    "label": t["label"],
                    "description": t["description"],
                    "timeout_sec": t["timeout_sec"],
                    "running": t["id"] in running,
                }
                for t in tasks
            ],
            "runs": runs,
        }

    def start(self, task_id: str, requested_by: str = "") -> dict:
        if not isinstance(task_id, str) or not _ID_RE.fullmatch(task_id):
            return {"accepted": False, "reason": "bad-id"}
        tasks, _source, _problems = load_tasks(self.tasks_path)
        task = next((t for t in tasks if t["id"] == task_id), None)
        if task is None:
            return {"accepted": False, "reason": "unknown-id"}
        if not os.path.isfile(task["path"]):
            return {
                "accepted": False,
                "reason": "not-applicable",
                "detail": f"script not found: {task['path']}",
            }
        with self._lock:
            active = [r for r in self.runs if r["state"] == "running"]
            if any((r["task"] == task_id for r in active)):
                return {"accepted": False, "reason": "already-running"}
            if len(active) >= MAX_RUNNING:
                return {"accepted": False, "reason": "busy", "detail": f"{MAX_RUNNING} tasks already running"}
            self._seq += 1
            started = time.time()
            run = {
                "run_id": f"{socket.gethostname()}-{int(started)}-{self._seq}",
                "task": task_id,
                "label": task["label"],
                "state": "running",
                "requested_by": str(requested_by or "")[:64],
                "started": started,
                "finished": None,
                "exit_code": None,
                "log_tail": "",
            }
            self.runs.insert(0, run)
            self._stoppers[run["run_id"]] = Stopper()
            self.runs = self.runs[:HISTORY] + [r for r in self.runs[HISTORY:] if r["state"] == "running"]
        try:
            threading.Thread(
                target=self._run, args=(task, run["run_id"]), daemon=True, name=f"Task-{task_id}"
            ).start()
        except Exception as exc:
            self._finish(run["run_id"], "failed", None, f"could not start: {exc}")
            return {"accepted": False, "reason": "start-failed"}
        return {"accepted": True, "run_id": run["run_id"], "task": task_id, "started": started}

    def stop(self, run_id: str, requested_by: str = "") -> dict:
        if not isinstance(run_id, str) or not run_id:
            return {"accepted": False, "reason": "bad-run-id"}
        with self._lock:
            run = next((r for r in self.runs if r["run_id"] == run_id), None)
            if run is None:
                return {"accepted": False, "reason": "unknown-run"}
            stopper = self._stoppers.get(run_id)
            if run["state"] != "running" or stopper is None:
                return {"accepted": False, "reason": "not-running", "state": run["state"]}
            run.setdefault("stop_requested_by", str(requested_by or "")[:64] or "?")
            task_id = run["task"]
        refusal = {"accepted": False, "reason": "not-running"}
        try:
            if stopper.end("stopped"):
                return {"accepted": True, "run_id": run_id, "task": task_id}
        except Exception as exc:
            refusal = {
                "accepted": False,
                "reason": "stop-failed",
                "detail": f"{type(exc).__name__}: {exc}"[:200],
            }
        with self._lock:
            run.pop("stop_requested_by", None)
        return refusal

    def _finish(self, run_id: str, state: str, code, out: str) -> Optional[dict]:
        with self._lock:
            self._stoppers.pop(run_id, None)
            for run in self.runs:
                if run["run_id"] == run_id:
                    run.update(
                        state=state,
                        exit_code=code,
                        log_tail=str(out or "")[-TAIL_CHARS:],
                        finished=time.time(),
                    )
                    return dict(run)
        return None

    def _run(self, task: dict, run_id: str) -> None:
        state, code, out = ("failed", None, "interrupted")
        with self._lock:
            stopper = self._stoppers.get(run_id) or Stopper()
        args = [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            task["path"],
        ] + task["args"]
        try:
            code, out = self.runner(args, task["timeout_sec"], stopper)
            state = "done" if code == 0 else "failed"
        except Exception as exc:
            state, code, out = ("failed", None, f"{type(exc).__name__}: {exc}")
        finally:
            if stopper.cause == "stopped":
                state, code = ("stopped", None)
            run = self._finish(run_id, state, code, out)
        if run is None:
            return
        word = {"done": "OK", "stopped": "STOPPED by " + run.get("stop_requested_by", "?")}.get(
            state, "FAILED"
        )
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        _append_log(
            f"{stamp} task {task['id']} run {run_id} by {run['requested_by'] or '?'} {word} exit={code} {run['finished'] - run['started']:.1f}s\n{run['log_tail']}\n\n"
        )
        try:
            self.log(f"task: {task['id']} {('ok' if state == 'done' else word)} exit={code}")
        except Exception:
            pass
        if state == "failed" and callable(self.on_failure):
            try:
                self.on_failure(task["id"], code, run["log_tail"])
            except Exception:
                pass


def fleet_payload(nodes: list[dict], local: dict, gather: Callable[..., list[dict]]) -> dict:
    rows = gather(nodes, "/tasks", lambda: local)
    return {
        "ok": True,
        "host": socket.gethostname(),
        "ts": time.time(),
        "tasks": (local or {}).get("tasks") or [],
        "rows": rows,
    }

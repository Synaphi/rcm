"""The Setup tab's checks and installs, defined in apps.json."""

from __future__ import annotations
import csv
import io
import json
import os
import re
import socket
import subprocess
import threading
import time
from typing import Callable, Optional

try:
    import psutil
except Exception:
    psutil = None
import app_paths

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
APPS_PATH = os.path.join(app_paths.INSTALL_DIR, "apps.json")
CHECK_INTERVAL_SEC = 600.0
SCHEMA = 1
CHECK_TYPES = ("task", "service", "run-key", "startup", "file", "reboot-pending")
INSTALL_TYPES = ("builtin", "run-key", "ps1", "winget")
UNINSTALL_TYPES = ("run-key-delete", "ps1")
BUILTIN_ACTIONS = ("register-autostart",)
STATES = ("ok", "missing", "warn", "error", "n/a")
_ID_RE = re.compile("^[a-z0-9][a-z0-9-]{0,39}$")
_WINGET_RE = re.compile("^[A-Za-z0-9][A-Za-z0-9.+_-]{0,99}$")
_PS1_ARG_RE = re.compile("^-[A-Za-z][A-Za-z0-9]{0,31}$")
_RUN_VALUE_RE = re.compile('^"?[^"<>|&^]+\\.exe"?$', re.IGNORECASE)
INSTALL_TIMEOUT_SEC = 900.0
_RUN_KEY = "Software\\Microsoft\\Windows\\CurrentVersion\\Run"
_APPROVED_RUN = "Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\StartupApproved\\Run"
_APPROVED_FOLDER = "Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\StartupApproved\\StartupFolder"
BUILTIN_APPS = {
    "schema": 1,
    "apps": [
        {
            "id": "rcm-autostart",
            "label": "RCM autostart",
            "check": {"type": "task", "name": "RCM sign-in"},
            "install": {"type": "builtin", "action": "register-autostart"},
        },
        {
            "id": "pawnio",
            "label": "PawnIO (CPU temp)",
            "check": {"type": "service", "name": "PawnIO"},
            "install": {"type": "winget", "id": "namazso.PawnIO"},
        },
        {"id": "reboot-pending", "label": "No restart pending", "check": {"type": "reboot-pending"}},
    ],
}


def _text(value) -> str:
    return str(value or "").strip()


def _ps1_problem(spec: dict) -> str:
    problem = app_paths.script_problem(spec.get("path"))
    if problem:
        return problem
    args = spec.get("args") or []
    if not isinstance(args, list) or not all((isinstance(a, str) and _PS1_ARG_RE.fullmatch(a) for a in args)):
        return "ps1 args must be plain switches such as -Remove"
    return ""


def _run_values(spec: dict) -> list[str]:
    raw = spec.get("value")
    values = [_text(v) for v in (raw if isinstance(raw, list) else [raw])]
    if not values or len(values) > 5 or (not all((v and _RUN_VALUE_RE.fullmatch(v) for v in values))):
        return []
    return values


def validate_app(item) -> tuple[Optional[dict], str]:
    if not isinstance(item, dict):
        return (None, "item is not an object")
    app_id = _text(item.get("id"))
    if not _ID_RE.fullmatch(app_id):
        return (None, f"bad id {app_id!r}")
    label = _text(item.get("label")) or app_id
    check = item.get("check") if isinstance(item.get("check"), dict) else {}
    ctype = _text(check.get("type"))
    if ctype not in CHECK_TYPES:
        return (None, f"{app_id}: unknown check type {ctype!r} (needs a newer RCM)")
    if ctype in ("task", "service", "run-key", "startup") and (not _text(check.get("name"))):
        return (None, f"{app_id}: check needs a name")
    if ctype == "file" and (not _text(check.get("path"))):
        return (None, f"{app_id}: check needs a path")
    install = item.get("install") if isinstance(item.get("install"), dict) else None
    install_problem = ""
    if install is not None:
        itype = _text(install.get("type"))
        if itype not in INSTALL_TYPES:
            install_problem = f"unknown install type {itype!r}"
        elif itype == "builtin" and _text(install.get("action")) not in BUILTIN_ACTIONS:
            install_problem = f"unknown builtin action {install.get('action')!r}"
        elif itype == "ps1":
            install_problem = _ps1_problem(install)
        elif itype == "winget" and (not _WINGET_RE.fullmatch(_text(install.get("id")))):
            install_problem = "bad winget id"
        elif itype == "run-key" and (not (_text(install.get("name")) and _run_values(install))):
            install_problem = "run-key value must be one .exe path, no arguments"
    uninstall = item.get("uninstall") if isinstance(item.get("uninstall"), dict) else None
    if uninstall is not None and (
        _text(uninstall.get("type")) not in UNINSTALL_TYPES
        or (_text(uninstall.get("type")) == "ps1" and _ps1_problem(uninstall))
        or (_text(uninstall.get("type")) == "run-key-delete" and (not _text(uninstall.get("name"))))
    ):
        uninstall = None
    requires = item.get("requires") if isinstance(item.get("requires"), dict) else {}
    return (
        {
            "id": app_id,
            "label": label,
            "check": dict(check),
            "install": dict(install) if install else None,
            "install_problem": install_problem,
            "uninstall": dict(uninstall) if uninstall else None,
            "requires": dict(requires),
        },
        "",
    )


def parse_apps(data) -> tuple[list[dict], list[str]]:
    if not isinstance(data, dict) or not isinstance(data.get("apps"), list):
        raise ValueError("apps.json must be an object with an 'apps' list")
    apps, problems, seen = ([], [], set())
    for item in data["apps"]:
        app, problem = validate_app(item)
        if app is None:
            problems.append(problem)
        elif app["id"] in seen:
            problems.append(f"duplicate id {app['id']}")
        else:
            seen.add(app["id"])
            apps.append(app)
    return (apps, problems)


def load_apps(path: str = APPS_PATH) -> tuple[list[dict], str, list[str]]:
    """(items, 'file' or 'builtin', problems). Only the administrator's file counts."""
    problems: list[str] = []
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            apps, problems = parse_apps(json.load(f))
        return (apps, "file", problems)
    except FileNotFoundError:
        problems.append(f"apps.json not found: {path}")
    except Exception as exc:
        problems.append(f"apps.json unreadable: {type(exc).__name__}: {exc}"[:200])
    apps, more = parse_apps(BUILTIN_APPS)
    return (apps, "builtin", problems + more)


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("mbcs", "replace") if os.name == "nt" else raw.decode("latin-1")


def _run(args: list[str], timeout: float = 15.0, combine: bool = False) -> tuple[int, str]:
    proc = subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW,
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=10,
                creationflags=CREATE_NO_WINDOW,
            )
        except Exception:
            pass
        proc.kill()
        try:
            out, err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            out, err = (b"", b"")
        return (124, f"timed out after {timeout:g}s\n" + (out or err or b"").decode("utf-8", "replace"))
    if combine:
        text = _decode(out or b"")
        if err:
            text = (text + "\n" if text else "") + _decode(err)
        return (proc.returncode, text)
    return (proc.returncode, _decode(out or err or b""))


_TASK_STATUS = {"준비": "Ready", "실행 중": "Running", "사용 안 함": "Disabled", "대기 중": "Queued"}


def _task_status(text: str) -> str:
    text = str(text or "").strip()
    return _TASK_STATUS.get(text, text)


def check_task(name: str, runner=_run) -> tuple[str, str]:
    code, out = runner(["schtasks", "/query", "/tn", name, "/fo", "csv", "/nh"])
    if code != 0:
        return ("missing", f"task '{name}' not found")
    try:
        row = next(csv.reader(io.StringIO(out.strip())))
        status = _task_status(row[2] if len(row) > 2 else "")
    except Exception:
        status = ""
    if status.lower() == "disabled":
        return ("warn", f"task '{name}' is disabled")
    return ("ok", f"task '{name}' {status}".strip())


def check_service(name: str) -> tuple[str, str]:
    if psutil is None or not hasattr(psutil, "win_service_get"):
        return ("error", "service query unavailable")
    try:
        info = psutil.win_service_get(name).as_dict()
    except Exception:
        return ("missing", f"service '{name}' not installed")
    return ("ok", f"service '{name}' {info.get('status') or ''}".strip())


def _reg_values(hive, key: str) -> dict:
    import winreg

    out = {}
    try:
        handle = winreg.OpenKey(hive, key)
    except OSError:
        return out
    try:
        index = 0
        while True:
            try:
                name, value, _kind = winreg.EnumValue(handle, index)
            except OSError:
                break
            out[str(name)] = value
            index += 1
    finally:
        winreg.CloseKey(handle)
    return out


def _approved_disabled(values: dict, name: str) -> bool:
    for key, value in values.items():
        if key.lower() == name.lower() and isinstance(value, (bytes, bytearray)) and value:
            return bool(value[0] & 1)
    return False


def check_run_key(name: str) -> tuple[str, str]:
    import winreg

    values = _reg_values(winreg.HKEY_CURRENT_USER, _RUN_KEY)
    if not any((k.lower() == name.lower() for k in values)):
        return ("missing", f"HKCU Run value '{name}' not set")
    approved = _reg_values(winreg.HKEY_CURRENT_USER, _APPROVED_RUN)
    if _approved_disabled(approved, name):
        return ("warn", f"HKCU Run '{name}' is disabled in Task Manager")
    return ("ok", f"HKCU Run '{name}'")


def _startup_folders() -> list[tuple[str, str]]:
    out = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        out.append(("user", os.path.join(appdata, "Microsoft\\Windows\\Start Menu\\Programs\\Startup")))
    programdata = os.environ.get("ProgramData")
    if programdata:
        out.append(
            ("all users", os.path.join(programdata, "Microsoft\\Windows\\Start Menu\\Programs\\StartUp"))
        )
    return out


def _file_mentions(path: str, needle: str) -> bool:
    try:
        with open(path, "rb") as f:
            data = f.read(256 * 1024).lower()
    except OSError:
        return False
    low = needle.lower()
    return low.encode("utf-8") in data or low.encode("utf-16-le") in data


def startup_entries(name: str, exe: str = "", runner=_run, include_tasks: bool = True) -> list[dict]:
    import winreg

    name_l = name.lower()
    exe_l = exe.lower()
    found = []
    for hive, label in ((winreg.HKEY_CURRENT_USER, "HKCU"), (winreg.HKEY_LOCAL_MACHINE, "HKLM")):
        approved_run = _reg_values(hive, _APPROVED_RUN)
        for key, value in _reg_values(hive, _RUN_KEY).items():
            if key.lower() == name_l or (exe_l and exe_l in str(value).lower()):
                found.append(
                    {
                        "kind": "run-key",
                        "where": f"{label} Run '{key}'",
                        "disabled": _approved_disabled(approved_run, key),
                    }
                )
    approved_folder = _reg_values(winreg.HKEY_CURRENT_USER, _APPROVED_FOLDER)
    for scope, folder in _startup_folders():
        try:
            entries = os.listdir(folder)
        except OSError:
            continue
        for entry in entries:
            full = os.path.join(folder, entry)
            if not os.path.isfile(full) or entry.lower() == "desktop.ini":
                continue
            if name_l in entry.lower() or (exe_l and _file_mentions(full, exe)):
                found.append(
                    {
                        "kind": "startup-folder",
                        "where": f"Startup folder ({scope}) '{entry}'",
                        "disabled": _approved_disabled(approved_folder, entry),
                    }
                )
    if include_tasks and exe_l:
        try:
            code, out = runner(["schtasks", "/query", "/fo", "csv", "/v", "/nh"], timeout=30.0)
        except Exception:
            code, out = (1, "")
        if code == 0:
            seen = set()
            for row in csv.reader(io.StringIO(out)):
                if len(row) < 2 or not any((exe_l in str(c).lower() for c in row)):
                    continue
                task = row[1].strip()
                if task and task not in seen:
                    seen.add(task)
                    disabled = any((_task_status(c).lower() == "disabled" for c in row))
                    found.append({"kind": "task", "where": f"task '{task}'", "disabled": disabled})
    return found


def check_startup(name: str, exe: str = "", runner=_run) -> tuple[str, str]:
    found = startup_entries(name, exe, runner=runner)
    if not found:
        return ("missing", f"'{name}' is not set to start at sign-in")
    enabled = [f for f in found if not f["disabled"]]
    where = "; ".join((f["where"] + (" (disabled)" if f["disabled"] else "") for f in found))
    if not enabled:
        return ("warn", f"registered but disabled: {where}")
    if len(enabled) > 1:
        return ("warn", f"registered {len(enabled)} times (starts twice): {where}")
    return ("ok", where)


def check_file(path: str) -> tuple[str, str]:
    full = os.path.expandvars(path)
    if os.path.exists(full):
        return ("ok", full)
    return ("missing", f"not found: {full}")


_REBOOT_KEYS = (
    (
        "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\WindowsUpdate\\Auto Update\\RebootRequired",
        "Windows Update",
    ),
    (
        "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Component Based Servicing\\RebootPending",
        "component servicing",
    ),
)


def check_reboot_pending() -> tuple[str, str]:
    import winreg

    why = []
    for key, label in _REBOOT_KEYS:
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key))
            why.append(label)
        except OSError:
            pass
    if why:
        return ("warn", "restart pending (" + ", ".join(why) + ")")
    return ("ok", "no restart pending")


def requirement_gap(requires: dict) -> str:
    path = _text(requires.get("file"))
    if path and (not os.path.exists(os.path.expandvars(path))):
        return f"needs {os.path.expandvars(path)}"
    anyof = requires.get("any_file")
    if (
        isinstance(anyof, list)
        and anyof
        and (not any((os.path.exists(os.path.expandvars(_text(p))) for p in anyof)))
    ):
        return "needs one of " + ", ".join((os.path.expandvars(_text(p)) for p in anyof))
    return ""


def check_app(app: dict, runner=_run) -> dict:
    check = app["check"]
    ctype = check.get("type")
    try:
        gap = requirement_gap(app.get("requires") or {})
        if gap:
            state, detail = ("n/a", gap)
        elif ctype == "task":
            state, detail = check_task(_text(check.get("name")), runner=runner)
        elif ctype == "service":
            state, detail = check_service(_text(check.get("name")))
        elif ctype == "run-key":
            state, detail = check_run_key(_text(check.get("name")))
        elif ctype == "startup":
            state, detail = check_startup(_text(check.get("name")), _text(check.get("exe")), runner=runner)
        elif ctype == "file":
            state, detail = check_file(_text(check.get("path")))
        elif ctype == "reboot-pending":
            state, detail = check_reboot_pending()
        else:
            state, detail = ("error", f"unknown check type {ctype!r}")
    except Exception as exc:
        state, detail = ("error", f"check failed: {type(exc).__name__}: {exc}"[:200])
    install = app.get("install") or {}
    return {
        "id": app["id"],
        "label": app["label"],
        "state": state,
        "detail": detail,
        "install_type": _text(install.get("type")),
        "installable": bool(install) and (not app.get("install_problem")),
        "install_problem": app.get("install_problem") or "",
        "removable": bool(app.get("uninstall")),
        "checked_at": time.time(),
    }


def apps_log_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "RayClusterManager", "apps.log")


def _append_apps_log(text: str) -> None:
    try:
        path = apps_log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > 512 * 1024:
            os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        pass


def _set_run_value(name: str, value: Optional[str]) -> None:
    import winreg

    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE)
    try:
        if value is None:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    finally:
        winreg.CloseKey(key)


def execute(
    spec: dict, builtin: Optional[dict] = None, runner=None, set_run_value=None
) -> tuple[bool, Optional[int], str]:
    kind = _text(spec.get("type"))
    set_run_value = set_run_value or _set_run_value
    if kind == "builtin":
        action = (builtin or {}).get(_text(spec.get("action")))
        if not callable(action):
            return (False, None, f"builtin action {spec.get('action')!r} unavailable")
        detail = action()
        return (True, 0, str(detail or "done"))
    if kind == "run-key":
        candidates = [os.path.expandvars(v) for v in _run_values(spec)]
        value = next(
            (v for v in candidates if _RUN_VALUE_RE.fullmatch(v) and os.path.isfile(v.strip('"'))), ""
        )
        if not value:
            return (False, None, "program not found: " + " | ".join(candidates))
        set_run_value(_text(spec.get("name")), value)
        return (True, 0, f"HKCU Run '{spec.get('name')}' = {value}")
    if kind == "run-key-delete":
        set_run_value(_text(spec.get("name")), None)
        return (True, 0, f"HKCU Run '{spec.get('name')}' removed")
    if kind == "ps1":
        path = _text(spec.get("path"))
        if not os.path.isfile(path):
            return (False, None, f"script not found: {path}")
        args = [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            path,
        ] + list(spec.get("args") or [])
    elif kind == "winget":
        args = [
            "winget",
            "install",
            "--id",
            _text(spec.get("id")),
            "-e",
            "--silent",
            "--accept-package-agreements",
            "--accept-source-agreements",
            "--disable-interactivity",
        ]
    else:
        return (False, None, f"unsupported type {kind!r}")
    code, out = (runner or _run)(args, timeout=INSTALL_TIMEOUT_SEC)
    return (code == 0, code, out)


def run_checks(apps: list[dict], runner=_run) -> list[dict]:
    return [check_app(app, runner=runner) for app in apps]


class AppsMonitor(threading.Thread):

    def __init__(
        self,
        version: str = "",
        interval: float = CHECK_INTERVAL_SEC,
        apps_path: str = APPS_PATH,
        log: Optional[Callable[[str], None]] = None,
        runner=_run,
    ):
        super().__init__(daemon=True, name="AppsMonitor")
        self.version = version
        self.interval = max(30.0, float(interval))
        self.apps_path = apps_path
        self.log = log or (lambda _msg: None)
        self.runner = runner
        self.builtin_actions: dict = {}
        self.jobs: dict = {}
        self._jobs_lock = threading.Lock()
        self.last: Optional[dict] = None
        self._last_logged = None
        self._check_lock = threading.Lock()
        self._halt = threading.Event()
        self._wake = threading.Event()

    def check_now(self, wait: Optional[float] = None) -> dict:
        if not self._check_lock.acquire(timeout=-1 if wait is None else wait):
            return self.last or {
                "ok": False,
                "host": socket.gethostname(),
                "error": "a Setup check is still running",
                "apps": [],
            }
        try:
            return self._check_locked()
        finally:
            self._check_lock.release()

    def _check_locked(self) -> dict:
        apps, source, problems = load_apps(self.apps_path)
        results = run_checks(apps, runner=self.runner)
        with self._jobs_lock:
            jobs = {k: dict(v) for k, v in self.jobs.items()}
        for result in results:
            job = jobs.get(result["id"])
            if job:
                result["job"] = job
                if job.get("state") == "running":
                    result["state"] = "installing"
                    result["detail"] = f"{job.get('op')} running since " + time.strftime(
                        "%H:%M:%S", time.localtime(job["started"])
                    )
        payload = {
            "ok": True,
            "host": socket.gethostname(),
            "version": self.version,
            "checked_at": time.time(),
            "source": source,
            "problems": problems,
            "apps": results,
        }
        self.last = payload
        summary = " ".join((f"{r['id']}={r['state']}" for r in results))
        key = (source, summary)
        if key != self._last_logged:
            self._last_logged = key
            self.log(f"setup: checked {len(results)} items ({source}) {summary}")
        return payload

    def start_job(self, app_id: str, op: str = "install") -> dict:
        if op not in ("install", "uninstall"):
            return {"accepted": False, "reason": "bad-op"}
        apps, _source, _problems = load_apps(self.apps_path)
        app = next((a for a in apps if a["id"] == app_id), None)
        if app is None:
            return {"accepted": False, "reason": "unknown-id"}
        spec = app.get("install") if op == "install" else app.get("uninstall")
        if not spec or (op == "install" and app.get("install_problem")):
            return {"accepted": False, "reason": f"not-{op}able", "detail": app.get("install_problem") or ""}
        gap = requirement_gap(app.get("requires") or {})
        if gap:
            return {"accepted": False, "reason": "not-applicable", "detail": gap}
        with self._jobs_lock:
            if (self.jobs.get(app_id) or {}).get("state") == "running":
                return {"accepted": False, "reason": "already-running"}
            started = time.time()
            self.jobs[app_id] = {"op": op, "state": "running", "started": started}
        try:
            threading.Thread(
                target=self._run_job,
                args=(app, op, dict(spec), started),
                daemon=True,
                name=f"SetupJob-{app_id}",
            ).start()
        except Exception as exc:
            with self._jobs_lock:
                self.jobs[app_id] = {
                    "op": op,
                    "state": "failed",
                    "exit_code": None,
                    "log_tail": f"could not start: {exc}",
                    "started": time.time(),
                    "finished": time.time(),
                }
            return {"accepted": False, "reason": "start-failed"}
        return {"accepted": True, "id": app_id, "op": op, "started": started}

    def _run_job(self, app: dict, op: str, spec: dict, started: Optional[float] = None) -> None:
        started = time.time() if started is None else started
        ok, code, out = (False, None, "interrupted")
        try:
            ok, code, out = execute(spec, self.builtin_actions, runner=self.runner)
        except Exception as exc:
            ok, code, out = (False, None, f"{type(exc).__name__}: {exc}")
        finally:
            tail = str(out or "")[-1500:]
            with self._jobs_lock:
                self.jobs[app["id"]] = {
                    "op": op,
                    "state": "done" if ok else "failed",
                    "exit_code": code,
                    "log_tail": tail,
                    "started": started,
                    "finished": time.time(),
                }
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        _append_apps_log(
            f"{stamp} {op} {app['id']} ({spec.get('type')}) {('OK' if ok else 'FAILED')} exit={code} {time.time() - started:.1f}s\n{tail}\n\n"
        )
        try:
            self.log(f"setup: {op} {app['id']} {('ok' if ok else 'FAILED')} exit={code}")
        except Exception:
            pass
        try:
            self.check_now(wait=60.0)
        except Exception:
            pass

    def latest(self, max_age: Optional[float] = None) -> dict:
        last = self.last
        if last is None or (
            max_age is not None and time.time() - float(last.get("checked_at") or 0) > max_age
        ):
            return self.check_now(wait=20.0)
        return last

    def request(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._halt.set()
        self._wake.set()

    def run(self) -> None:
        while not self._halt.is_set():
            try:
                self.check_now()
            except Exception as exc:
                try:
                    self.log(f"setup: check error: {type(exc).__name__}: {exc}")
                except Exception:
                    pass
            self._wake.wait(self.interval)
            self._wake.clear()


def columns(apps_payload: Optional[dict]) -> list[dict]:
    return [{"id": a["id"], "label": a["label"]} for a in (apps_payload or {}).get("apps") or []]


def fleet_payload(nodes: list[dict], local: dict, gather: Callable[..., list[dict]]) -> dict:
    rows = gather(nodes, "/apps", lambda: local)
    return {
        "ok": True,
        "host": socket.gethostname(),
        "ts": time.time(),
        "columns": columns(local),
        "rows": rows,
    }

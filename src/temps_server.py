"""The agent: measures this PC and answers other PCs on port 8866."""

from __future__ import annotations
import json
import os
import hashlib
import socket
import subprocess
import sys
import threading
import time
import ipaddress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Optional
from urllib.parse import parse_qs
import agent_api
import alerts
import fleet_query
import remote_tasks
import setup_apps
from release_info import (
    BUILD_DATE as _APP_BUILD_DATE,
    BUILD_TAG as _APP_BUILD_TAG,
    DISPLAY_VERSION as _APP_VERSION,
)

try:
    import sensor_poller

    _HAS_SENSOR_POLLER = True
    _SENSOR_IMPORT_ERROR = ""
except Exception as _sensor_exc:
    sensor_poller = None
    _HAS_SENSOR_POLLER = False
    _SENSOR_IMPORT_ERROR = f"{type(_sensor_exc).__name__}: {_sensor_exc}"
try:
    import psutil

    _HAS_PSUTIL = True
except Exception as _psutil_exc:
    psutil = None
    _HAS_PSUTIL = False
    _PSUTIL_IMPORT_ERROR = f"{type(_psutil_exc).__name__}: {_psutil_exc}"
DEFAULT_PORT = 8866
_SERVER_START_TS = time.time()
_HEALTH_BINARY_PATH = None
_HEALTH_BINARY_SHA256 = None
_METRICS_LIFECYCLE_LOCK = threading.Lock()
_METRICS_LOCK = threading.Lock()
_METRICS_CACHE: dict = {}
_METRICS_STOP: Optional[threading.Event] = None
_METRICS_THREAD: Optional[threading.Thread] = None
_METRICS_GENERATION = 0
_METRICS_WATCHDOG: Optional[threading.Thread] = None
_METRICS_WATCHDOG_STOP: Optional[threading.Event] = None
_METRICS_LAST_RESPAWN = 0.0
_DISK_IO_LOCK = threading.Lock()
_DISK_IO_LAST = None
_NET_IO_LOCK = threading.Lock()
_NET_IO_BASE = None
_NET_IO_LAST = None
_CONN_LOCK = threading.Lock()
_CONN_CACHE = None
_CONN_PROBE_ACTIVE_SINCE: Optional[float] = None
_DISK_LOCK = threading.Lock()
_DISK_CACHE = None
_DISK_PROBE_ACTIVE_SINCE: Optional[float] = None
_STORAGE_TEMP_MAX_AGE_SEC = 10.0
_METRICS_WEDGE_SEC = 12.0
_METRICS_WATCHDOG_INTERVAL_SEC = 4.0
_METRICS_RESPAWN_COOLDOWN_SEC = 30.0
_METRICS_RESPAWN_COOLDOWN_MAX_SEC = 900.0
_METRICS_RESPAWN_MAX_STREAK = 20
_METRICS_RESPAWN_STREAK = 0
_METRICS_RESPAWN_EXHAUSTED = False
_CONN_TTL_SEC = 30.0
_CONN_PROBE_TIMEOUT_SEC = 60.0
_DISK_TTL_SEC = 2.0
_DISK_PROBE_TIMEOUT_SEC = 60.0


def _current_binary_path() -> str:
    if getattr(sys, "frozen", False):
        return sys.executable
    return os.path.abspath(__file__)


def _binary_sha256() -> str:
    global _HEALTH_BINARY_PATH, _HEALTH_BINARY_SHA256
    path = _current_binary_path()
    if _HEALTH_BINARY_PATH == path and _HEALTH_BINARY_SHA256:
        return _HEALTH_BINARY_SHA256
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        _HEALTH_BINARY_PATH = path
        _HEALTH_BINARY_SHA256 = h.hexdigest().upper()
        return _HEALTH_BINARY_SHA256
    except Exception as exc:
        return f"<sha unavailable: {type(exc).__name__}>"


def _safe_round(value, digits=1):
    try:
        if value is None:
            return None
        return round(float(value), digits)
    except Exception:
        return None


def _empty_system_metrics() -> dict:
    return {
        "os_cpu_pct": None,
        "ram_total_gb": None,
        "ram_used_gb": None,
        "ram_available_gb": None,
        "ram_pct": None,
        "disks": [],
        "disk_io_bps": None,
        "disk_active": False,
        "disk_error": "",
        "net_down_bps": None,
        "net_up_bps": None,
        "net_down_total_bytes": None,
        "net_up_total_bytes": None,
        "metrics_uptime_sec": _safe_round(time.time() - _SERVER_START_TS, 1),
        "conn_label": "",
        "conn_type": "",
        "conn_name": "",
        "conn_category": "",
        "conn_error": "",
        "net_error": "",
        "metrics_ts": time.time(),
        "metrics_error": "",
        "host": socket.gethostname(),
    }


def _system_metrics() -> dict:
    payload = _empty_system_metrics()
    payload.update(_connection_summary())
    if not _HAS_PSUTIL:
        payload["metrics_error"] = _PSUTIL_IMPORT_ERROR
        return payload
    try:
        vm = psutil.virtual_memory()
        cpu_pct = psutil.cpu_percent(interval=None)
        if cpu_pct == 0.0:
            cpu_pct = psutil.cpu_percent(interval=0.05)
        payload.update(
            {
                "os_cpu_pct": _safe_round(cpu_pct, 1),
                "ram_total_gb": _safe_round(vm.total / 1024**3, 1),
                "ram_used_gb": _safe_round((vm.total - vm.available) / 1024**3, 1),
                "ram_available_gb": _safe_round(vm.available / 1024**3, 1),
                "ram_pct": _safe_round(vm.percent, 1),
            }
        )
        payload.update(_disk_metrics())
        payload.update(_net_metrics())
    except Exception as exc:
        payload["metrics_error"] = f"{type(exc).__name__}: {exc}"
    return payload


def _norm_drive(name: str) -> str:
    text = str(name or "").strip().upper()
    if not text:
        return ""
    if len(text) == 1:
        return f"{text}:"
    return text[:2] if text[1:2] == ":" else text


def _disk_activity() -> tuple[Optional[float], bool]:
    global _DISK_IO_LAST
    if not _HAS_PSUTIL:
        return (None, False)
    try:
        cur = psutil.disk_io_counters()
        if cur is None:
            return (None, False)
        now = time.time()
        read_bytes = int(getattr(cur, "read_bytes", 0) or 0)
        write_bytes = int(getattr(cur, "write_bytes", 0) or 0)
        with _DISK_IO_LOCK:
            prev = _DISK_IO_LAST
            _DISK_IO_LAST = (now, read_bytes, write_bytes)
        if not prev:
            return (0.0, False)
        prev_ts, prev_read, prev_write = prev
        dt = max(0.001, now - float(prev_ts))
        delta = max(0, read_bytes - int(prev_read)) + max(0, write_bytes - int(prev_write))
        bps = delta / dt
        return (_safe_round(bps, 1), bps >= 64 * 1024)
    except Exception:
        return (None, False)


def _empty_disk_metrics() -> dict:
    return {"disks": [], "disk_io_bps": None, "disk_active": False, "disk_error": ""}


def _probe_disk_metrics() -> dict:
    payload = _empty_disk_metrics()
    if not _HAS_PSUTIL:
        payload["disk_error"] = _PSUTIL_IMPORT_ERROR
        return payload
    io_bps, active = _disk_activity()
    storage_temps = _latest_storage_temperatures()
    payload["disk_io_bps"] = io_bps
    payload["disk_active"] = active
    for drive in ("C:",):
        root = drive + "\\" if os.name == "nt" else drive
        rec = {
            "drive": _norm_drive(drive),
            "present": False,
            "total_gb": None,
            "used_gb": None,
            "free_gb": None,
            "pct": None,
            "active": False,
            "io_bps": io_bps,
            "temperature_c": _safe_round(storage_temps.get(_norm_drive(drive)), 1),
        }
        try:
            usage = psutil.disk_usage(root)
            rec.update(
                {
                    "present": True,
                    "total_gb": _safe_round(usage.total / 1024**3, 1),
                    "used_gb": _safe_round(usage.used / 1024**3, 1),
                    "free_gb": _safe_round(usage.free / 1024**3, 1),
                    "pct": _safe_round(usage.percent, 1),
                    "active": active,
                }
            )
        except Exception as exc:
            rec["error"] = f"{type(exc).__name__}"
        payload["disks"].append(rec)
    return payload


def _refresh_disk_metrics(started_at: float) -> None:
    global _DISK_CACHE, _DISK_PROBE_ACTIVE_SINCE
    try:
        payload = _probe_disk_metrics()
        stamp = time.time()
        with _DISK_LOCK:
            previous = _DISK_CACHE
            if not previous or stamp >= previous[0]:
                _DISK_CACHE = (stamp, payload)
    except Exception:
        pass
    finally:
        with _DISK_LOCK:
            if _DISK_PROBE_ACTIVE_SINCE == started_at:
                _DISK_PROBE_ACTIVE_SINCE = None


def _disk_metrics() -> dict:
    global _DISK_PROBE_ACTIVE_SINCE
    now = time.time()
    spawn_at = None
    with _DISK_LOCK:
        cached = _DISK_CACHE
        fresh = bool(cached) and now - cached[0] < _DISK_TTL_SEC
        if not fresh:
            started = _DISK_PROBE_ACTIVE_SINCE
            if started is None or now - started > _DISK_PROBE_TIMEOUT_SEC:
                _DISK_PROBE_ACTIVE_SINCE = now
                spawn_at = now
    if spawn_at is not None:
        threading.Thread(
            target=_refresh_disk_metrics, args=(spawn_at,), daemon=True, name="DiskProbe"
        ).start()
    with _DISK_LOCK:
        cached = _DISK_CACHE
    if not cached:
        payload = _empty_disk_metrics()
        payload["disk_error"] = "disk probe pending"
        return payload
    payload = dict(cached[1])
    payload["disks"] = [dict(d) for d in payload.get("disks") or []]
    age = max(0.0, now - cached[0])
    if age >= _METRICS_WEDGE_SEC and (not payload.get("disk_error")):
        payload["disk_error"] = f"disk probe stale {age:.0f}s"
    return payload


def _latest_storage_temperatures() -> dict[str, float]:
    if not _HAS_SENSOR_POLLER:
        return {}
    try:
        reading = sensor_poller.last()
        age = time.time() - float(getattr(reading, "ts", 0.0) or 0.0)
        if age < 0 or age > _STORAGE_TEMP_MAX_AGE_SEC:
            return {}
        values = getattr(reading, "storage_temps_c", {})
        if not isinstance(values, dict):
            return {}
        result = {}
        for drive, value in values.items():
            normalized = _norm_drive(drive)
            rounded = _safe_round(value, 1)
            if normalized and rounded is not None and (0 < rounded < 150):
                result[normalized] = rounded
        return result
    except Exception:
        return {}


def _kill_process_tree(proc) -> None:
    if _HAS_PSUTIL:
        try:
            for child in psutil.Process(proc.pid).children(recursive=True):
                try:
                    child.kill()
                except Exception:
                    pass
        except Exception:
            pass
    try:
        proc.kill()
    except Exception:
        pass


def _run_hidden(args, timeout=2.0) -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=flags,
    )
    try:
        out, _err = proc.communicate(timeout=timeout)
        return out or ""
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        out, _err = proc.communicate(timeout=1.0)
        return out or ""


def _powershell_profiles() -> list[dict]:
    if os.name != "nt":
        return []
    cmd = "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); Get-NetConnectionProfile -ErrorAction SilentlyContinue | Select-Object Name,InterfaceAlias,NetworkCategory,IPv4Connectivity,IPv6Connectivity | ConvertTo-Json -Compress"
    out = _run_hidden(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd], timeout=2.0
    ).strip()
    if not out:
        return []
    data = json.loads(out)
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return [d for d in data if isinstance(d, dict)]
    return []


def _wifi_ssid() -> str:
    if os.name != "nt":
        return ""
    try:
        out = _run_hidden(
            ["cmd.exe", "/d", "/c", "chcp 65001 >nul & netsh wlan show interfaces"], timeout=2.0
        )
    except Exception:
        return ""
    for raw in out.splitlines():
        line = raw.strip()
        key, separator, value = line.partition(":")
        if separator and key.strip().lower() == "ssid":
            ssid = value.strip()
            if ssid and "�" not in ssid:
                return ssid
    return ""


def _conn_kind(alias: str, name: str) -> str:
    text = f"{alias} {name}".lower()
    if "tailscale" in text:
        return "TS"
    if "wi-fi" in text or "wifi" in text or "wireless" in text or ("wlan" in text):
        return "Wi"
    if "ethernet" in text:
        return "Eth"
    return "Local"


def _conn_category(value) -> str:
    if value == 0 or str(value).strip() == "0":
        return "Pub"
    if value == 1 or str(value).strip() == "1":
        return "Priv"
    if value == 2 or str(value).strip() == "2":
        return "Domain"
    text = str(value or "").strip()
    if text.lower().startswith("priv"):
        return "Priv"
    if text.lower().startswith("pub"):
        return "Pub"
    return text[:6] if text else ""


def _conn_connectivity(profile: dict) -> str:
    vals = [profile.get("IPv4Connectivity"), profile.get("IPv6Connectivity")]
    if any((v == 4 or str(v).strip() == "4" for v in vals)):
        return "Internet"
    if any((v == 3 or str(v).strip() == "3" for v in vals)):
        return "Local"
    if any((v == 0 or str(v).strip() == "0" for v in vals)):
        return "Offline"
    vals = [str(v or "") for v in vals]
    joined = " ".join(vals)
    if "Internet" in joined:
        return "Internet"
    if "LocalNetwork" in joined:
        return "Local"
    if "Disconnected" in joined:
        return "Offline"
    return joined or ""


def _profile_score(profile: dict) -> tuple:
    alias = str(profile.get("InterfaceAlias") or "")
    name = str(profile.get("Name") or "")
    kind = _conn_kind(alias, name)
    conn = _conn_connectivity(profile)
    is_ts = kind == "TS"
    is_internet = conn == "Internet"
    is_local = conn == "Local"
    kind_rank = {"Wi": 0, "Eth": 1, "Local": 2, "TS": 3}.get(kind, 2)
    return (
        0 if is_internet and (not is_ts) else 1 if is_local and (not is_ts) else 2 if is_ts else 3,
        kind_rank,
        alias.lower(),
    )


def _compact_conn_label(kind: str, name: str, category: str, connectivity: str) -> str:
    if connectivity == "Offline":
        return "Offline"
    if kind == "Wi":
        clean = str(name or "").strip()
        if not clean or clean.lower() in ("network", "unidentified network"):
            clean = category or "Wi"
        return f"Wi:{clean}"[:12]
    if kind == "Eth":
        return f"Eth:{category or 'net'}"[:12]
    if kind == "TS":
        return "TS"
    return "Local"


def _adapter_fallback_label() -> str:
    if not _HAS_PSUTIL:
        return "Offline"
    try:
        stats = psutil.net_if_stats()
        active = [
            name
            for name, st in stats.items()
            if getattr(st, "isup", False) and "loopback" not in name.lower()
        ]
        if not active:
            return "Offline"
        if any(("tailscale" not in name.lower() for name in active)):
            return "Local"
        return "TS"
    except Exception:
        return "Offline"


def _empty_connection_summary() -> dict:
    return {
        "conn_label": "",
        "conn_type": "",
        "conn_name": "",
        "conn_category": "",
        "conn_connectivity": "",
        "conn_error": "",
    }


def _probe_connection_summary() -> dict:
    payload = _empty_connection_summary()
    try:
        profiles = _powershell_profiles()
        if not profiles:
            payload["conn_label"] = _adapter_fallback_label()
            payload["conn_type"] = payload["conn_label"]
        else:
            profiles.sort(key=_profile_score)
            chosen = profiles[0]
            alias = str(chosen.get("InterfaceAlias") or "")
            name = str(chosen.get("Name") or "")
            kind = _conn_kind(alias, name)
            category = _conn_category(chosen.get("NetworkCategory"))
            connectivity = _conn_connectivity(chosen)
            if kind == "Wi":
                name = _wifi_ssid() or name
            label = _compact_conn_label(kind, name, category, connectivity)
            payload.update(
                {
                    "conn_label": label,
                    "conn_type": kind,
                    "conn_name": name,
                    "conn_category": category,
                    "conn_connectivity": connectivity,
                }
            )
    except Exception as exc:
        payload["conn_label"] = _adapter_fallback_label()
        payload["conn_error"] = f"{type(exc).__name__}: {exc}"
    return payload


def _refresh_connection_summary(started_at: float) -> None:
    global _CONN_CACHE, _CONN_PROBE_ACTIVE_SINCE
    try:
        payload = _probe_connection_summary()
        stamp = time.time()
        with _CONN_LOCK:
            previous = _CONN_CACHE
            if not previous or stamp >= previous[0]:
                _CONN_CACHE = (stamp, dict(payload))
    except Exception:
        pass
    finally:
        with _CONN_LOCK:
            if _CONN_PROBE_ACTIVE_SINCE == started_at:
                _CONN_PROBE_ACTIVE_SINCE = None


def _connection_summary() -> dict:
    global _CONN_PROBE_ACTIVE_SINCE
    now = time.time()
    spawn_at = None
    with _CONN_LOCK:
        cached = _CONN_CACHE
        fresh = bool(cached) and now - cached[0] < _CONN_TTL_SEC
        if not fresh:
            started = _CONN_PROBE_ACTIVE_SINCE
            if started is None or now - started > _CONN_PROBE_TIMEOUT_SEC:
                _CONN_PROBE_ACTIVE_SINCE = now
                spawn_at = now
    if spawn_at is not None:
        threading.Thread(
            target=_refresh_connection_summary, args=(spawn_at,), daemon=True, name="ConnProbe"
        ).start()
    with _CONN_LOCK:
        cached = _CONN_CACHE
    if not cached:
        payload = _empty_connection_summary()
        payload["conn_error"] = "conn probe pending"
        return payload
    payload = dict(cached[1])
    age = max(0.0, now - cached[0])
    if age >= _CONN_TTL_SEC and (not payload.get("conn_error")):
        payload["conn_error"] = f"conn probe stale {age:.0f}s"
    return payload


def _net_metrics() -> dict:
    global _NET_IO_BASE, _NET_IO_LAST
    payload = {
        "net_down_bps": None,
        "net_up_bps": None,
        "net_down_total_bytes": None,
        "net_up_total_bytes": None,
        "net_error": "",
    }
    if not _HAS_PSUTIL:
        payload["net_error"] = _PSUTIL_IMPORT_ERROR
        return payload
    try:
        cur = psutil.net_io_counters()
        if cur is None:
            payload["net_error"] = "net counters unavailable"
            return payload
        now = time.time()
        recv = int(getattr(cur, "bytes_recv", 0) or 0)
        sent = int(getattr(cur, "bytes_sent", 0) or 0)
        with _NET_IO_LOCK:
            if _NET_IO_BASE is None:
                _NET_IO_BASE = (recv, sent)
            prev = _NET_IO_LAST
            _NET_IO_LAST = (now, recv, sent)
            base_recv, base_sent = _NET_IO_BASE
        payload["net_down_total_bytes"] = max(0, recv - int(base_recv))
        payload["net_up_total_bytes"] = max(0, sent - int(base_sent))
        if prev is None:
            payload["net_down_bps"] = 0.0
            payload["net_up_bps"] = 0.0
            return payload
        prev_ts, prev_recv, prev_sent = prev
        dt = max(0.001, now - float(prev_ts))
        payload["net_down_bps"] = _safe_round(max(0, recv - int(prev_recv)) / dt, 1)
        payload["net_up_bps"] = _safe_round(max(0, sent - int(prev_sent)) / dt, 1)
    except Exception as exc:
        payload["net_error"] = f"{type(exc).__name__}: {exc}"
    return payload


def metrics_payload() -> dict:
    payload = temp_payload()
    payload.update(cached_system_metrics())
    return payload


def _metrics_cache_age_sec() -> Optional[float]:
    with _METRICS_LOCK:
        stamp = _METRICS_CACHE.get("metrics_ts") if _METRICS_CACHE else None
    try:
        return max(0.0, time.time() - float(stamp))
    except (TypeError, ValueError):
        return None


def _spawn_metrics_worker(interval_sec: float, watchdog=None) -> None:
    global _METRICS_THREAD, _METRICS_STOP, _METRICS_GENERATION, _METRICS_CACHE
    with _METRICS_LIFECYCLE_LOCK:
        if watchdog is not None and _METRICS_WATCHDOG_STOP is not watchdog:
            return
        _METRICS_GENERATION += 1
        generation = _METRICS_GENERATION
        if _METRICS_STOP is not None:
            _METRICS_STOP.set()
        stop_event = threading.Event()
        _METRICS_STOP = stop_event
        with _METRICS_LOCK:
            if not _METRICS_CACHE:
                _METRICS_CACHE = _empty_system_metrics()

    def loop():
        global _METRICS_CACHE
        while not stop_event.is_set():
            try:
                payload = _system_metrics()
            except Exception:
                payload = None
            if payload is not None:
                with _METRICS_LIFECYCLE_LOCK:
                    if generation == _METRICS_GENERATION and _METRICS_STOP is stop_event:
                        with _METRICS_LOCK:
                            _METRICS_CACHE = payload
            if stop_event.wait(timeout=interval_sec):
                break

    thread = threading.Thread(target=loop, daemon=True, name=f"SysMetricsPoll-{generation}")
    with _METRICS_LIFECYCLE_LOCK:
        if generation != _METRICS_GENERATION:
            return
        _METRICS_THREAD = thread
        thread.start()


def _respawn_cooldown_sec() -> float:
    return min(_METRICS_RESPAWN_COOLDOWN_MAX_SEC, _METRICS_RESPAWN_COOLDOWN_SEC * 2**_METRICS_RESPAWN_STREAK)


def metrics_health() -> dict:
    age = _metrics_cache_age_sec()
    return {
        "metrics_poller_ok": bool(age is not None and age <= _METRICS_WEDGE_SEC),
        "metrics_age_sec": _safe_round(age, 3) if age is not None else None,
        "metrics_respawns": _METRICS_RESPAWN_STREAK,
        "metrics_respawn_exhausted": _METRICS_RESPAWN_EXHAUSTED,
    }


def _metrics_watchdog_loop(interval_sec: float, stop_event: threading.Event) -> None:
    global _METRICS_LAST_RESPAWN, _METRICS_RESPAWN_STREAK
    global _METRICS_RESPAWN_EXHAUSTED
    while not stop_event.wait(timeout=_METRICS_WATCHDOG_INTERVAL_SEC):
        with _METRICS_LIFECYCLE_LOCK:
            if _METRICS_WATCHDOG_STOP is not stop_event:
                return
            running = _METRICS_THREAD
        if running is None:
            continue
        age = _metrics_cache_age_sec()
        if age is None or age <= _METRICS_WEDGE_SEC:
            _METRICS_RESPAWN_STREAK = 0
            _METRICS_RESPAWN_EXHAUSTED = False
            continue
        if _METRICS_RESPAWN_EXHAUSTED:
            continue
        now = time.monotonic()
        if now - _METRICS_LAST_RESPAWN < _respawn_cooldown_sec():
            continue
        _METRICS_LAST_RESPAWN = now
        if _METRICS_RESPAWN_STREAK >= _METRICS_RESPAWN_MAX_STREAK:
            _METRICS_RESPAWN_EXHAUSTED = True
            continue
        _METRICS_RESPAWN_STREAK += 1
        try:
            _spawn_metrics_worker(interval_sec, stop_event)
        except Exception:
            pass


def _start_metrics_watchdog(interval_sec: float) -> None:
    global _METRICS_WATCHDOG, _METRICS_WATCHDOG_STOP
    with _METRICS_LIFECYCLE_LOCK:
        current = _METRICS_WATCHDOG
        current_stop = _METRICS_WATCHDOG_STOP
        if (
            current is not None
            and current.is_alive()
            and (current_stop is not None)
            and (not current_stop.is_set())
        ):
            return
        stop_event = threading.Event()
        _METRICS_WATCHDOG_STOP = stop_event
        thread = threading.Thread(
            target=_metrics_watchdog_loop,
            args=(interval_sec, stop_event),
            daemon=True,
            name="SysMetricsWatchdog",
        )
        _METRICS_WATCHDOG = thread
    thread.start()


def start_background_metrics(interval_sec: float = 1.5):
    with _METRICS_LIFECYCLE_LOCK:
        running = _METRICS_THREAD is not None and _METRICS_THREAD.is_alive()
    if not running:
        _spawn_metrics_worker(interval_sec)
    _start_metrics_watchdog(interval_sec)


def stop_background_metrics():
    global _METRICS_THREAD, _METRICS_STOP, _METRICS_GENERATION
    global _METRICS_WATCHDOG, _METRICS_WATCHDOG_STOP
    with _METRICS_LIFECYCLE_LOCK:
        t = _METRICS_THREAD
        stop_event = _METRICS_STOP
        watchdog = _METRICS_WATCHDOG
        watchdog_stop = _METRICS_WATCHDOG_STOP
        _METRICS_GENERATION += 1
        _METRICS_THREAD = None
        _METRICS_STOP = None
        _METRICS_WATCHDOG = None
        _METRICS_WATCHDOG_STOP = None
    if watchdog_stop is not None:
        watchdog_stop.set()
    if stop_event is not None:
        stop_event.set()
    if watchdog is not None and watchdog.is_alive():
        try:
            watchdog.join(timeout=2.0)
        except Exception:
            pass
    if t is not None and t.is_alive():
        try:
            t.join(timeout=6.0)
        except Exception:
            pass


def cached_system_metrics() -> dict:
    with _METRICS_LOCK:
        data = dict(_METRICS_CACHE) if _METRICS_CACHE else _empty_system_metrics()
    if isinstance(data.get("disks"), list):
        data["disks"] = [dict(item) for item in data["disks"] if isinstance(item, dict)]
    try:
        age = max(0.0, time.time() - float(data.get("metrics_ts")))
        data["metrics_age_sec"] = _safe_round(age, 3)
    except (TypeError, ValueError):
        age = None
        data["metrics_age_sec"] = None
    if age is not None and age > _METRICS_WEDGE_SEC and (not data.get("metrics_error")):
        suffix = " (respawn exhausted)" if _METRICS_RESPAWN_EXHAUSTED else ""
        data["metrics_error"] = f"poller stalled {age:.1f}s{suffix}"
    return data


def temp_payload() -> dict:
    if not _HAS_SENSOR_POLLER:
        return {
            "cpu_pkg": None,
            "cpu_max": None,
            "gpu": None,
            "cpu_power_w": None,
            "gpu_power_w": None,
            "gpu_load_pct": None,
            "cpu_name": "",
            "gpu_name": "",
            "storage_temps_c": {},
            "ts": time.time(),
            "error": _SENSOR_IMPORT_ERROR,
        }
    reading = sensor_poller.last()
    payload = reading.to_dict()
    age = time.time() - reading.ts if reading.ts else 1e9
    if age > max(30.0, 3.0 * getattr(sensor_poller.start_background_poll, "interval_sec", 2.0)):
        payload.update(cpu_pkg=None, cpu_max=None, gpu=None, storage_temps_c={})
    if reading.error or age > 8.0:
        payload["cpu_power_w"] = None
        payload["gpu_power_w"] = None
        payload["gpu_load_pct"] = None
    return payload


_ASSIST_PATHS = frozenset(
    ("/agent", "/apps", "/apps/fleet", "/tasks", "/tasks/fleet", "/alerts", "/alerts/fleet")
)
_LOOPBACK = (ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128"))
_TAILSCALE = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))


def _within(address, networks) -> bool:
    """True when the address is in one of the networks (IPv4-mapped IPv6 counts as IPv4)."""
    try:
        ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return any(ip.version == net.version and ip in net for net in networks)


def connection_allowed(client, local) -> bool:
    """Only this PC, or a Tailscale client that arrived on this PC's Tailscale address.

    The firewall rule says the same.  This check still holds when Windows
    Firewall is off or somebody added a wider rule for the program.
    """
    if _within(client, _LOOPBACK):
        return _within(local, _LOOPBACK)
    return _within(client, _TAILSCALE) and _within(local, _TAILSCALE)


def _without_output(data):
    if isinstance(data, dict):
        return {
            k: "" if k in ("log_tail", "requested_by", "stop_requested_by") else _without_output(v)
            for k, v in data.items()
        }
    return [_without_output(v) for v in data] if isinstance(data, (list, tuple)) else data


class _AgentServer(ThreadingHTTPServer):
    """Drops every other connection before reading a single byte of it."""

    daemon_threads = True

    def verify_request(self, request, client_address) -> bool:
        try:
            return connection_allowed(client_address[0], request.getsockname()[0])
        except Exception:
            return False

    def handle_error(self, request, client_address) -> None:
        pass


class _TempsHandler(BaseHTTPRequestHandler):
    server_version = "RCM"
    sys_version = ""

    def log_message(self, format, *args):
        pass

    def setup(self):
        super().setup()
        try:
            self.connection.settimeout(5.0)
        except Exception:
            pass

    def _send_json(self, code: int, payload: dict):
        if not self._local_client() and self._client_ip() not in (
            getattr(self.server, "control_allowed_hosts", None) or set()
        ):
            payload = _without_output(payload)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._host_header_ok():
            self._send_json(403, {"ok": False, "reason": "host_header"})
            return
        path = (self.path or "/").split("?", 1)[0].rstrip("/")
        if path == "" or path == "/temps":
            try:
                payload = temp_payload()
            except Exception as exc:
                payload = {"error": f"{type(exc).__name__}: {exc}"}
            self._send_json(200, payload)
        elif path == "/metrics":
            try:
                payload = metrics_payload()
            except Exception as exc:
                payload = {"error": f"{type(exc).__name__}: {exc}"}
            self._send_json(200, payload)
        elif path == "/health":
            payload = {
                "ok": True,
                "version": _APP_VERSION,
                "build_date": _APP_BUILD_DATE,
                "build_tag": _APP_BUILD_TAG,
                "host": socket.gethostname(),
            }
            if self._local_client():
                # Another start of RCM on this PC needs these to tell builds apart.
                payload.update(
                    {
                        "pid": os.getpid(),
                        "binary": _current_binary_path(),
                        "sha256": _binary_sha256(),
                        "sha256_source": "binary_path",
                    }
                )
            try:
                payload.update(metrics_health())
            except Exception as exc:
                payload["metrics_health_error"] = f"{type(exc).__name__}: {exc}"
            provider = getattr(self.server, "health_provider", None)
            if callable(provider) and self._local_client():
                try:
                    extra = provider()
                    if isinstance(extra, dict):
                        payload.update(extra)
                except Exception as exc:
                    payload["health_provider_error"] = f"{type(exc).__name__}: {exc}"
            self._send_json(200, payload)
        elif path == "/ping":
            body = b"pong"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path in _ASSIST_PATHS:
            self._get_assist(path)
        else:
            self._send_json(404, {"error": "not found"})

    def _host_header_ok(self) -> bool:
        host = str(self.headers.get("Host") or "").strip().lower()
        if host.startswith("["):
            host = host[1:].split("]", 1)[0]
        else:
            host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        host = host.rstrip(".")
        if "." not in host:  # no website has a name without a dot
            return bool(host)
        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            pass
        me = socket.gethostname().lower()
        return host == me or host.endswith(".ts.net")

    def _query(self) -> dict:
        raw = (self.path or "").split("?", 1)
        if len(raw) < 2:
            return {}
        return {k: v[-1] for k, v in parse_qs(raw[1]).items() if v}

    def _fleet_nodes(self) -> list:
        provider = getattr(self.server, "fleet_nodes_provider", None)
        try:
            nodes = provider() if callable(provider) else []
        except Exception:
            nodes = []
        return [n for n in nodes or [] if isinstance(n, dict)]

    def _local_apps(self, refresh: bool = False) -> dict:
        monitor = getattr(self.server, "apps_monitor", None)
        if monitor is None:
            return {
                "ok": False,
                "host": socket.gethostname(),
                "error": "Setup checks are not running",
                "apps": [],
            }
        return monitor.check_now(wait=20.0) if refresh else monitor.latest()

    def _get_assist(self, path: str) -> None:
        query = self._query()
        port = int(getattr(self.server, "server_port", 0) or DEFAULT_PORT)

        def ask(nodes, sub, local_fn):
            return fleet_query.gather(nodes, sub, local_fn, port=port)

        try:
            if path == "/agent":
                payload = agent_api.manifest(port)
                if self._local_client():
                    payload["controller_ips"] = sorted(
                        getattr(self.server, "control_allowed_hosts", None) or []
                    )
                self._send_json(200, payload)
            elif path == "/apps":
                self._send_json(200, self._local_apps(refresh=query.get("refresh") == "1"))
            elif path == "/apps/fleet":
                local = self._local_apps(refresh=query.get("refresh") == "1")
                self._send_json(200, setup_apps.fleet_payload(self._fleet_nodes(), local, ask))
            elif path in ("/alerts", "/alerts/fleet"):
                monitor = getattr(self.server, "alert_monitor", None)
                if monitor is None:
                    self._send_json(503, {"ok": False, "reason": "unavailable"})
                elif path == "/alerts":
                    self._send_json(200, monitor.payload(since=query.get("since", "")))
                else:
                    local = monitor.payload()
                    rows = ask(self._fleet_nodes(), "/alerts", lambda: local)
                    self._send_json(200, alerts.fleet_payload(local, rows, query.get("since_ts")))
            else:
                runner = getattr(self.server, "task_runner", None)
                if runner is None:
                    self._send_json(503, {"ok": False, "reason": "unavailable"})
                    return
                local = runner.catalog()
                if path == "/tasks":
                    self._send_json(200, local)
                else:
                    self._send_json(200, remote_tasks.fleet_payload(self._fleet_nodes(), local, ask))
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": type(exc).__name__})

    def _client_ip(self) -> str:
        try:
            return str(self.client_address[0] or "")
        except Exception:
            return ""

    def _local_client(self) -> bool:
        return self._client_ip() in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def _read_small_json(self, limit: int = 4096):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except Exception:
            length = 0
        if length <= 0 or length > limit:
            return None
        try:
            self._body_read = True
            raw = self.rfile.read(length)
            if len(raw) != length:
                return None
            body = json.loads(raw.decode("utf-8"))
            return body if isinstance(body, dict) else None
        except Exception:
            return None

    def _control_refused(self, header: str) -> bool:
        """Answer 403 and return True unless controller_ips names this caller.

        Programs on this PC are callers like any other: RCM is elevated and they
        may not be.  RCM's own window does not come through here.
        """
        allowed = getattr(self.server, "control_allowed_hosts", None) or set()
        if (
            self._client_ip() not in allowed
            or not self._host_header_ok()
            or self.headers.get("Origin") is not None
        ):
            reason = "forbidden"
        elif self.headers.get("X-RCM-Control") != header:
            reason = "header_missing"
        else:
            return False
        self._send_json(403, {"ok": False, "reason": reason, "host": socket.gethostname()})
        return True

    def _post_apps_job(self, op: str) -> None:
        host = socket.gethostname()
        if self._control_refused("apps-v1"):
            return
        body = self._read_small_json()
        if (
            not isinstance(body, dict)
            or set(body) != {"id"}
            or not isinstance(body["id"], str)
            or not body["id"]
        ):
            self._send_json(400, {"ok": False, "reason": "invalid_fields", "host": host})
            return
        monitor = getattr(self.server, "apps_monitor", None)
        if monitor is None:
            self._send_json(503, {"ok": False, "reason": "unavailable", "host": host})
            return
        result = dict(monitor.start_job(body["id"], op))
        result["ok"] = bool(result.get("accepted"))
        result["host"] = host
        self._send_json(202 if result["ok"] else 409, result)

    def _post_task(self, field: str) -> None:
        host = socket.gethostname()
        if self._control_refused("tasks-v1"):
            return
        body = self._read_small_json()
        if (
            not isinstance(body, dict)
            or set(body) - {field, "requested_by"}
            or (not isinstance(body.get(field), str))
            or (not isinstance(body.get("requested_by", ""), str))
        ):
            self._send_json(400, {"ok": False, "reason": "invalid_fields", "host": host})
            return
        runner = getattr(self.server, "task_runner", None)
        if runner is None:
            self._send_json(503, {"ok": False, "reason": "unavailable", "host": host})
            return
        who = " ".join((p for p in (self._client_ip(), body.get("requested_by", "")) if p))
        act = runner.start if field == "id" else runner.stop
        result = dict(act(body[field], requested_by=who))
        result["ok"] = bool(result.get("accepted"))
        result["host"] = host
        self._send_json(202 if result["ok"] else 409, result)

    def do_POST(self):
        self._body_read = False
        try:
            self._route_post()
        finally:
            self._drop_unread_body()

    def _drop_unread_body(self) -> None:
        if self._body_read:
            return
        try:
            left = min(int(self.headers.get("Content-Length") or 0), 65536)
            deadline = time.monotonic() + 1.0
            while left > 0:
                wait = deadline - time.monotonic()
                if wait <= 0:
                    return
                self.connection.settimeout(wait)
                chunk = self.rfile.read1(left)
                if not chunk:
                    return
                left -= len(chunk)
        except Exception:
            pass

    def _route_post(self):
        path = (self.path or "/").split("?", 1)[0].rstrip("/")
        if path == "/tasks/run":
            self._post_task("id")
        elif path == "/tasks/stop":
            self._post_task("run_id")
        elif path == "/apps/install":
            self._post_apps_job("install")
        elif path == "/apps/uninstall":
            self._post_apps_job("uninstall")
        else:
            self._send_json(404, {"error": "not found"})


class TempsServer(threading.Thread):

    def __init__(
        self,
        port: int = DEFAULT_PORT,
        bind: str = "0.0.0.0",
        health_provider: Optional[Callable[[], dict]] = None,
        control_allowed_hosts: Optional[set[str]] = None,
        fleet_nodes_provider: Optional[Callable[[], list]] = None,
        apps_monitor=None,
        task_runner=None,
        alert_monitor=None,
    ):
        super().__init__(daemon=True, name="TempsServer")
        self.task_runner = task_runner
        self.alert_monitor = alert_monitor
        self.fleet_nodes_provider = fleet_nodes_provider
        self.apps_monitor = apps_monitor
        self.port = port
        self.bind = bind
        self.health_provider = health_provider
        self.control_allowed_hosts = set(control_allowed_hosts or ())
        self._server: Optional[_AgentServer] = None
        self._ready = threading.Event()
        self.error: Optional[str] = None
        self._abandoned = False
        self._cancelled = False
        self._serving = False

    def run(self):
        try:
            if _HAS_PSUTIL:
                try:
                    psutil.cpu_percent(interval=0.05)
                except Exception:
                    pass
            self._server = _AgentServer((self.bind, self.port), _TempsHandler)
            self._server.health_provider = self.health_provider
            self._server.control_allowed_hosts = set(self.control_allowed_hosts)
            self._server.fleet_nodes_provider = self.fleet_nodes_provider
            self._server.apps_monitor = self.apps_monitor
            self._server.task_runner = self.task_runner
            self._server.alert_monitor = self.alert_monitor
            if not self._cancelled:
                start_background_metrics()
            if self._cancelled:
                raise RuntimeError("stopped before it was ready")
            self._serving = True
            self._ready.set()
            self._server.serve_forever(poll_interval=0.5)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            self._ready.set()
        finally:
            if self._server is not None and (not self._serving):
                self._server.server_close()
            if not self._abandoned and (not (self._serving and self._cancelled)):
                stop_background_metrics()

    def abandon(self) -> None:
        self._abandoned = True
        server = self._server
        if server is None:
            return
        try:
            threading.Thread(target=server.shutdown, daemon=True, name="TempsServerShutdown").start()
        except Exception:
            pass
        try:
            server.server_close()
        except Exception:
            pass

    def _end_loop(self, server) -> None:
        waiter = threading.Thread(target=server.shutdown, daemon=True, name="TempsServerShutdown")
        waiter.start()
        waiter.join(timeout=5.0)

    def stop(self):
        self._cancelled = True
        stop_background_metrics()
        if self._server is not None:
            try:
                if self._serving and (not self._abandoned):
                    self._end_loop(self._server)
            except Exception:
                pass
            try:
                self._server.server_close()
            except Exception:
                pass

    def wait_ready(self, timeout: float = 3.0) -> bool:
        return self._ready.wait(timeout=timeout) and self.error is None


if __name__ == "__main__":
    import time

    if _HAS_SENSOR_POLLER:
        sensor_poller.start_background_poll(interval_sec=2.0)
    else:
        print(f"sensor_poller unavailable: {_SENSOR_IMPORT_ERROR}")
    srv = TempsServer()
    srv.start()
    if not srv.wait_ready():
        print(f"server failed: {srv.error}")
        raise SystemExit(1)
    print(f"serving on http://0.0.0.0:{srv.port}/temps")
    print("ctrl-c to stop. test from another machine: curl http://<ip>:8866/temps")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        srv.stop()
        if _HAS_SENSOR_POLLER:
            sensor_poller.stop_background_poll()

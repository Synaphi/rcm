"""RCM's window, settings, tray icon, RDP launch and start-up."""

from __future__ import annotations
import base64
import ctypes
from ctypes import wintypes
from concurrent.futures import ThreadPoolExecutor
import hashlib
import ipaddress
import json
import math
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import traceback

_IS_WIN = os.name == "nt"
_DPI_AWARENESS = "not-windows"


def _enable_dpi_awareness():
    global _DPI_AWARENESS
    if not _IS_WIN:
        return
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        ctx = ctypes.c_void_p(-4)
        if user32.SetProcessDpiAwarenessContext(ctx):
            _DPI_AWARENESS = "per-monitor-v2"
        else:
            _DPI_AWARENESS = f"pmv2 failed err={ctypes.get_last_error()}"
    except Exception as exc:
        _DPI_AWARENESS = f"pmv2 failed: {type(exc).__name__}"
    try:
        result = ctypes.windll.shcore.SetProcessDpiAwareness(2)
        _DPI_AWARENESS += f"; per-monitor hresult={result}"
    except Exception as exc:
        _DPI_AWARENESS += f"; shcore pm failed: {type(exc).__name__}"
        try:
            result = ctypes.windll.shcore.SetProcessDpiAwareness(1)
            _DPI_AWARENESS += f"; system hresult={result}"
        except Exception as exc2:
            _DPI_AWARENESS += f"; shcore system failed: {type(exc2).__name__}"
            try:
                ctypes.windll.user32.SetProcessDPIAware()
                _DPI_AWARENESS += "; user32-aware"
            except Exception as exc3:
                _DPI_AWARENESS += f"; user32 failed: {type(exc3).__name__}"
    try:
        awareness = ctypes.c_int(-1)
        ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(awareness))
        _DPI_AWARENESS += f"; current={awareness.value}"
    except Exception:
        pass


_enable_dpi_awareness()
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import dataclass, field, replace
from datetime import datetime
from tkinter import ttk, messagebox
from typing import Callable, Optional
import psutil
import requests
from release_info import (
    BUILD_DATE as APP_BUILD_DATE,
    BUILD_TAG as APP_BUILD_TAG,
    DISPLAY_VERSION as APP_VERSION,
)
import tailscale_nodes
from windows_credentials import delete_rdp_credential, rdp_credential_exists, rdp_credential_matches

try:
    import pystray
    from PIL import Image

    _HAS_TRAY = True
except Exception:
    pystray = None
    Image = None
    _HAS_TRAY = False
try:
    import sensor_poller

    _HAS_SENSOR = True
    _sensor_import_error = ""
except Exception as _sensor_exc:
    sensor_poller = None
    _HAS_SENSOR = False
    _sensor_import_error = f"{type(_sensor_exc).__name__}: {_sensor_exc}"
try:
    import temps_server

    _HAS_TEMPS_SERVER = True
    _temps_server_import_error = ""
except Exception as _server_exc:
    temps_server = None
    _HAS_TEMPS_SERVER = False
    _temps_server_import_error = f"{type(_server_exc).__name__}: {_server_exc}"
import alerts
import fleet_query
import remote_tasks
import tasks_ui
import setup_apps
import virtual_desktops

_HAS_TEMP = _HAS_SENSOR and _HAS_TEMPS_SERVER
_temp_import_error = "; ".join((e for e in (_sensor_import_error, _temps_server_import_error) if e))
try:
    from status_board_content import BoardFeed

    _HAS_STATUS_BOARD_CONTENT = True
    _status_board_content_error = ""
except Exception as _board_exc:
    BoardFeed = None
    _HAS_STATUS_BOARD_CONTENT = False
    _status_board_content_error = f"{type(_board_exc).__name__}: {_board_exc}"
import help_text

try:
    from process_cleanup import CleanupPolicy
    from process_cleanup_ui import ProcessCleanupDialog

    _HAS_PROCESS_CLEANUP = True
    _process_cleanup_import_error = ""
except Exception as _cleanup_exc:
    CleanupPolicy = None
    ProcessCleanupDialog = None
    _HAS_PROCESS_CLEANUP = False
    _process_cleanup_import_error = f"{type(_cleanup_exc).__name__}: {_cleanup_exc}"
APP_NAME = "Ray Cluster Manager"
CREATE_NO_WINDOW = 134217728
CREATE_NEW_PROCESS_GROUP = 512
_mutex_handle = None
_startup_gate_handle = None
_singleton_guard_state = "unknown"


def singleton_guard_state() -> str:
    return _singleton_guard_state


AGENT_CHECK_SEC = 30.0
AGENT_CHECK_TIMEOUT_SEC = 10.0
AGENT_CHECK_FAILURES = 4
ALERT_TOAST_POLL_SEC = 60
UI_STALL_SEC = 60
UI_WATCHDOG_POLL_SEC = 15
SINGLETON_MUTEX_NAME = "Global\\RayClusterManager_singleton"
STARTUP_GATE_MUTEX_NAME = "Global\\RayClusterManager_startup"
ELEVATED_CHILD_FLAG = "--rcm-elevated-child"
SAME_BUILD_MIN_AGE_SEC = 25.0
ELEVATION_HANDOFF_WAIT_SEC = 25.0
AUTO_UI_SCALING_FLOOR = 96.0 / 72.0
AUTO_UI_SCALING_CEILING = 3.0
MAIN_BASE_WIDTH = 1120
MAIN_MIN_WIDTH = 620


def comfort_floor_for_screen(screen_w, floor=AUTO_UI_SCALING_FLOOR):
    try:
        sw = int(screen_w)
    except (TypeError, ValueError):
        return floor
    if sw >= 3840:
        tier = 2.0
    elif sw >= 2560:
        tier = 1.67
    elif sw >= 1920:
        tier = 1.5
    else:
        tier = floor
    return max(floor, float(tier))


def clamp_scaling(value, floor=AUTO_UI_SCALING_FLOOR, ceiling=AUTO_UI_SCALING_CEILING):
    try:
        v = float(value)
        if v <= 0 or v != v:
            raise ValueError
        return max(floor, min(ceiling, v))
    except (TypeError, ValueError):
        return floor


def fit_scale(dpi, screen_w):
    try:
        measured_dpi = float(dpi or 0.0)
    except (TypeError, ValueError):
        measured_dpi = 0.0
    if measured_dpi > 0:
        measured = clamp_scaling(measured_dpi / 72.0)
    else:
        measured = clamp_scaling(comfort_floor_for_screen(screen_w))
    return round(float(measured), 3)


def fit_width(scale, screen_w, base_w=MAIN_BASE_WIDTH, min_w=MAIN_MIN_WIDTH):
    scaled = int(round(int(base_w) * (float(scale) / AUTO_UI_SCALING_FLOOR)))
    try:
        screen_max = max(int(min_w), int(screen_w) - 40)
    except (TypeError, ValueError):
        screen_max = scaled
    return max(int(min_w), min(scaled, screen_max))


def scaled_px(px, scale):
    try:
        return int(round(int(px) * float(scale) / AUTO_UI_SCALING_FLOOR))
    except (TypeError, ValueError):
        return int(px)


def content_fit_geometry(
    text_width_px,
    char_width_px,
    node_count,
    row_height_px,
    chrome_width_px,
    chrome_height_px,
    work_area,
    current_xy=(0, 0),
    min_size=(620, 430),
    right_margin_chars=2,
    spare_rows=1,
    vertical_scrollbar_width_px=0,
    horizontal_scrollbar_height_px=0,
):
    try:
        wx, wy, ww, wh = (int(v) for v in work_area)
    except (TypeError, ValueError):
        wx, wy, ww, wh = (0, 0, 1920, 1080)
    ww, wh = (max(1, ww), max(1, wh))
    min_w, min_h = (max(1, int(v)) for v in min_size)
    text_w = max(0, int(text_width_px))
    char_w = max(1, int(char_width_px))
    rows = max(0, int(node_count)) + max(0, int(spare_rows))
    base_w = max(min_w, int(chrome_width_px) + text_w + max(0, int(right_margin_chars)) * char_w)
    base_h = max(min_h, int(chrome_height_px) + rows * max(1, int(row_height_px)))
    vbar_w = max(0, int(vertical_scrollbar_width_px))
    hbar_h = max(0, int(horizontal_scrollbar_height_px))
    horizontal = base_w > ww
    vertical = base_h > wh
    for _ in range(2):
        horizontal = horizontal or base_w + (vbar_w if vertical else 0) > ww
        vertical = vertical or base_h + (hbar_h if horizontal else 0) > wh
    desired_w = base_w + (vbar_w if vertical else 0)
    desired_h = base_h + (hbar_h if horizontal else 0)
    width, height = (min(desired_w, ww), min(desired_h, wh))
    try:
        cur_x, cur_y = (int(v) for v in current_xy)
    except (TypeError, ValueError):
        cur_x, cur_y = (wx, wy)
    x = max(wx, min(cur_x, wx + ww - width))
    y = max(wy, min(cur_y, wy + wh - height))
    return {
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "desired_width": desired_w,
        "desired_height": desired_h,
        "horizontal_scroll": horizontal,
        "vertical_scroll": vertical,
        "visible_rows": rows,
    }


NODE_COL_WIDTH = 11
NODE_RAM_COL_WIDTH = 6
NODE_USE_COL_WIDTH = 5
NODE_TEMP_COL_WIDTH = 3
NODE_TEMP_MAX_WIDTH = 7
NODE_DISK_COL_WIDTH = 11
NODE_NET_COL_WIDTH = 8
NODE_POWER_COL_WIDTH = 9
NODE_PING_COL_WIDTH = 4
NODE_CONN_COL_WIDTH = 16
DIAG_FONT_CHOICES = ("Consolas", "Terminal", "Fixedsys", "Courier New")
GRAY = "#c0c0c0"
GRAY_LT = "#dfdfdf"
GRAY_DK = "#808080"
GRAY_DKR = "#404040"
BLACK = "#000000"
WHITE = "#ffffff"
BLUE98 = "#000080"
RED = "#c00000"
GREEN = "#008000"


def app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def resource_path(rel: str) -> str:
    base = getattr(sys, "_MEIPASS", app_dir())
    p = os.path.join(base, rel)
    return p if os.path.exists(p) else os.path.join(app_dir(), rel)


def current_binary_path() -> str:
    return sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__)


def file_sha256(path: str, limit_bytes: Optional[int] = None) -> str:
    try:
        h = hashlib.sha256()
        read_total = 0
        with open(path, "rb") as f:
            while True:
                if limit_bytes is None:
                    chunk = f.read(1024 * 1024)
                else:
                    remain = max(0, int(limit_bytes) - read_total)
                    if remain <= 0:
                        break
                    chunk = f.read(min(1024 * 1024, remain))
                if not chunk:
                    break
                h.update(chunk)
                read_total += len(chunk)
        return h.hexdigest().upper()
    except Exception as exc:
        return f"<sha unavailable: {type(exc).__name__}>"


def config_dir() -> str:
    base = os.environ.get("APPDATA") or app_dir()
    d = os.path.join(base, "RayClusterManager")
    os.makedirs(d, exist_ok=True)
    return d


CONFIG_PATH = os.path.join(config_dir(), "config.json")
LOG_PATH = os.path.join(config_dir(), "ray_monitor.log")
TROUBLE_LOG_PATH = os.path.join(config_dir(), "trouble_log.log")
PROCESS_CLEANUP_LOG_PATH = os.path.join(config_dir(), "process_cleanup.log")
OPERATOR_POLICY_REVISION = 4
RETIRED_IPS = ()
DEFAULT_CONFIG = {
    "schema_version": 17,
    "this": {"ip": "auto"},
    "node_overrides": {},
    "tailscale_cache": [],
    "tailscale_poll_sec": 30.0,
    "tailscale_os_filter": ["windows", "linux"],
    "controller_ips": [],
    "operator_policy_revision": OPERATOR_POLICY_REVISION,
    "poll_interval": 1.5,
    "theme": "classic",
    "on_close": "tray",
    "autostart_login": True,
    "temp_enabled": True,
    "temp_warn_c": 80,
    "temp_critical_c": 100,
    "temp_port": 8866,
    "temp_poll_sec": 2.0,
    "metrics_enabled": True,
    "metrics_timeout_sec": 3.0,
    "node_row_mode": "compact",
    "diagnostic_font": "Consolas",
    "process_cleanup": {
        "sample_sec": 8.0,
        "grace_sec": 3.0,
        "result_max_age_sec": 60.0,
        "ignored_fingerprints": [],
    },
    "ui_scale_mode": "stable",
    "ui_scaling": "auto",
    "main_width": 0,
    "os_cpu_warn_pct": 80,
    "os_cpu_critical_pct": 95,
    "ram_warn_pct": 85,
    "ram_critical_pct": 95,
    "disk_warn_pct": 85,
    "disk_critical_pct": 95,
    "disk_free_warn_gb": 40,
    "alert_offline_skip": [],
    "alert_toast_hosts": [socket.gethostname()],
    "rdp_name_virtual_desktop": True,
}
_RAY_ERA_KEYS = (
    "head_ip",
    "head_port",
    "dashboard_port",
    "ray_exe",
    "nodes",
    "cluster_controller_ips",
    "cluster_manifest_path",
    "cluster_epoch",
    "removed_node_ips",
    "dashboard_timeout_sec",
    "dashboard_unreachable_failures",
    "dashboard_stale_grace_sec",
    "stop_on_quit",
    "start_on_launch",
    "temp_auto_pause",
    "ray_worker_fixed_ports",
    "ray_worker_node_manager_port",
    "ray_worker_object_manager_port",
    "ray_worker_runtime_env_agent_port",
    "ray_worker_dashboard_agent_grpc_port",
    "ray_worker_dashboard_agent_listen_port",
    "ray_worker_metrics_export_port",
    "ray_worker_min_port",
    "ray_worker_max_port",
    "head_whoami",
    "watchdog_enabled",
    "watchdog_interval_sec",
    "watchdog_stale_cycles",
    "head_dashboard_guard_enabled",
    "head_dashboard_guard_interval_sec",
    "head_dashboard_guard_cycles",
    "controller_backfill_applied",
)
_RETIRED_OPERATOR_IPS = ()


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    loaded_schema = 0
    user = {}
    read_failed = False
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            user = json.load(f)
        if isinstance(user, dict):
            try:
                loaded_schema = int(user.get("schema_version") or 0)
            except (TypeError, ValueError):
                loaded_schema = 0
            _deep_update(cfg, user)
            cfg["temp_port"] = normalized_rdp_port(cfg.get("temp_port"), 8866)
        else:
            print("config read error: root is not an object")
            _backup_corrupt_config()
            user = {}
    except FileNotFoundError:
        pass
    except (ValueError, UnicodeDecodeError) as exc:
        print("config read error:", exc)
        _backup_corrupt_config()
    except Exception as exc:
        print("config read error (kept):", exc)
        read_failed = True
    migrated = False
    if not read_failed:
        migrated = apply_operator_policy(cfg, user)
    if not isinstance(cfg.get("this"), dict):
        cfg["this"] = {}
    this_ip = str(cfg["this"].get("ip") or "auto").strip() or "auto"
    if cfg["this"] != {"ip": this_ip}:
        cfg["this"] = {"ip": this_ip}
        migrated = True
    if not isinstance(cfg.get("node_overrides"), dict):
        cfg["node_overrides"] = {}
        migrated = True
    if loaded_schema < 16 and (loaded_schema or isinstance(user.get("nodes"), list)):
        for ip, entry in tailscale_nodes.overrides_from_legacy_nodes(user.get("nodes")).items():
            if ip in RETIRED_IPS:
                continue
            merged = dict(cfg["node_overrides"].get(ip) or {})
            merged.update(entry)
            cfg["node_overrides"][ip] = merged
        for key in ("controller_ips",):
            kept = [ip for ip in cfg.get(key, []) or [] if str(ip).strip() not in _RETIRED_OPERATOR_IPS]
            cfg[key] = kept
        migrated = True
    for key in _RAY_ERA_KEYS:
        if key in cfg:
            cfg.pop(key, None)
            migrated = True
    if not isinstance(cfg.get("tailscale_cache"), list):
        cfg["tailscale_cache"] = []
        migrated = True
    configured_controllers = list(cfg.get("controller_ips", []) or [])
    expected_controllers = controller_allowlist(configured_controllers)
    if cfg.get("controller_ips") != expected_controllers:
        cfg["controller_ips"] = expected_controllers
        migrated = True
    if cfg.get("poll_interval") in (3, 5):
        cfg["poll_interval"] = 1.5
        migrated = True
    if cfg.get("on_close") != "tray":
        cfg["on_close"] = "tray"
        migrated = True
    if 0 < loaded_schema < 17 and cfg.get("autostart_login") is not True:
        cfg["autostart_login"] = True
        migrated = True
    if 0 < loaded_schema < 11:
        try:
            if float(cfg.get("metrics_timeout_sec") or 0.0) < 3.0:
                cfg["metrics_timeout_sec"] = 3.0
        except Exception:
            cfg["metrics_timeout_sec"] = 3.0
        try:
            if int(cfg.get("temp_port") or 0) == 18871:
                cfg["temp_port"] = DEFAULT_CONFIG["temp_port"]
        except Exception:
            pass
    if loaded_schema < DEFAULT_CONFIG["schema_version"]:
        cfg["schema_version"] = DEFAULT_CONFIG["schema_version"]
        migrated = True
    if migrated and (not read_failed):
        save_config(cfg)
    if os.environ.get("RCM_SKIP_UAC_FOR_TESTS") == "1":
        test_port = os.environ.get("RCM_TEST_TEMP_PORT")
        if test_port:
            try:
                port = int(test_port)
                if 0 < port <= 65535:
                    cfg["_persist_temp_port"] = cfg.get("temp_port")
                    cfg["temp_port"] = port
            except Exception:
                pass
    cfg["_runtime_config_read_failed"] = read_failed
    if read_failed:
        cfg["controller_ips"] = []
    return cfg


def save_config(cfg: dict, raise_on_error: bool = False) -> bool:
    tmp_path = None
    try:
        if cfg.get("_runtime_config_read_failed"):
            raise PermissionError("Config was not read; restart RCM before saving settings")
        data = json.loads(json.dumps(cfg))
        persist_temp_port = data.pop("_persist_temp_port", None)
        for key in list(data.keys()):
            if key.startswith("_runtime_") or key.startswith("_persist_"):
                data.pop(key, None)
        if (
            os.environ.get("RCM_SKIP_UAC_FOR_TESTS") == "1"
            and os.environ.get("RCM_TEST_TEMP_PORT")
            and (persist_temp_port is not None)
        ):
            data["temp_port"] = persist_temp_port
        tmp_path = CONFIG_PATH + f".tmp.{os.getpid()}.{threading.get_ident()}"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, CONFIG_PATH)
        return True
    except Exception as exc:
        print("config write error:", exc)
        if tmp_path:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        if raise_on_error:
            raise
        return False


def _backup_corrupt_config() -> None:
    try:
        if os.path.exists(CONFIG_PATH):
            os.replace(CONFIG_PATH, CONFIG_PATH + ".bak")
    except Exception:
        pass


def _deep_update(base: dict, extra: dict) -> None:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_update(base[k], v)
        else:
            base[k] = v


def _num_or_none(value) -> Optional[float]:
    try:
        number = None if value is None else float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number is not None and math.isfinite(number) else None


def _temperature(value) -> Optional[float]:
    number = _num_or_none(value)
    return number if number is not None and 0 < number <= 150 else None


def local_ip_towards(target_ip: str = "100.100.100.100") -> str:
    s = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect((target_ip, 9))
        ip = s.getsockname()[0]
        if ip and (not ip.startswith("127.")):
            return ip
    except Exception:
        pass
    finally:
        if s is not None:
            try:
                s.close()
            except Exception:
                pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip.startswith("100."):
                return ip
    except Exception:
        pass
    return ""


def _tcp_open(host: str, port: int, timeout: float = 0.18) -> bool:
    if not host or not port:
        return False
    s = None
    try:
        s = socket.create_connection((host, int(port)), timeout=timeout)
        return True
    except Exception:
        return False
    finally:
        if s is not None:
            try:
                s.close()
            except Exception:
                pass


def _tail_text(path: str, max_bytes: int = 65536) -> str:
    try:
        if not os.path.exists(path):
            return ""
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > max_bytes:
                f.seek(-max_bytes, os.SEEK_END)
            data = f.read()
        return data.decode("utf-8", errors="replace")
    except Exception:
        return ""


_LOG_WRITE_LOCK = threading.RLock()
_LOG_MAX_BYTES = 256 * 1024
_LEGACY_LOG_STALE_SEC = 60.0


def _append_log_record(path: str, text: str, max_bytes: int = _LOG_MAX_BYTES) -> None:
    with _LOG_WRITE_LOCK:
        if os.path.exists(path) and os.path.getsize(path) > max_bytes:
            try:
                os.replace(path, path + ".old")
            except OSError:
                pass
        with open(path, "a", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()


def _newer_legacy_log(
    path: str, now: Optional[float] = None, stale_after_sec: float = _LEGACY_LOG_STALE_SEC
) -> tuple[str, str]:
    legacy = path + ".old"
    if not os.path.exists(legacy):
        return (path, "")
    try:
        legacy_mtime = os.path.getmtime(legacy)
        if not os.path.exists(path) or os.path.getsize(path) == 0:
            return (legacy, "Warning: the active log is missing or empty; showing the newer legacy .old log.")
        current_mtime = os.path.getmtime(path)
        clock = time.time() if now is None else float(now)
        if legacy_mtime > current_mtime and clock - current_mtime >= max(0.0, stale_after_sec):
            return (legacy, "Warning: the active log is stale; showing the newer legacy .old log.")
    except OSError:
        pass
    return (path, "")


def _current_session_log(text: str) -> str:
    marker = f"v{APP_VERSION} build "
    idx = (text or "").rfind(marker)
    if idx < 0:
        return text or ""
    line_start = (text or "").rfind("\n", 0, idx)
    return (text or "")[line_start + 1 :]


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32),
        ("cntUsage", ctypes.c_uint32),
        ("th32ProcessID", ctypes.c_uint32),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", ctypes.c_uint32),
        ("cntThreads", ctypes.c_uint32),
        ("th32ParentProcessID", ctypes.c_uint32),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", ctypes.c_uint32),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def _image_pids(image_name: str) -> list[int]:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    for walk in (kernel32.Process32FirstW, kernel32.Process32NextW):
        walk.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ProcessEntry)]
        walk.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    snapshot = kernel32.CreateToolhelp32Snapshot(2, 0)
    if not snapshot or snapshot == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    pids = []
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(_ProcessEntry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        if not more:
            raise ctypes.WinError(ctypes.get_last_error())
        while more:
            if entry.szExeFile.lower() == image_name.lower():
                pids.append(int(entry.th32ProcessID))
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        if ctypes.get_last_error() not in (0, 18):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(snapshot)
    return pids


def _process_count(image_name: str) -> int:
    if not _IS_WIN:
        return 0
    try:
        return len(_image_pids(image_name))
    except Exception:
        return 0


def _rcm_process_pids_checked() -> tuple[Optional[list[int]], str]:
    """Other runs of this very program; one of the same name in another folder is left alone."""
    if not _IS_WIN:
        return ([], "")
    try:
        return ([pid for pid in _image_pids("RayClusterManager.exe") if not _runs_from_elsewhere(pid)], "")
    except Exception as exc:
        return (None, f"{type(exc).__name__}: {exc}")


def _runs_from_elsewhere(pid: int) -> bool:
    try:
        path = psutil.Process(pid).exe()
    except Exception:
        return True
    return os.path.normcase(path) != os.path.normcase(os.path.abspath(sys.executable))


def normalized_rdp_port(value, default=3389) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError, OverflowError):
        return int(default)
    return port if 1 <= port <= 65535 else int(default)


def rdp_target_address(host: str, port=3389) -> str:
    target = str(host or "").strip()
    target_port = normalized_rdp_port(port)
    if ":" in target and (not target.startswith("[")):
        target = f"[{target}]"
    return f"{target}:{target_port}"


def tcp_probe_state(host: str, port: int, timeout: float = 1.2) -> str:
    if not host:
        return "error"
    sock = None
    try:
        sock = socket.create_connection(
            (str(host), normalized_rdp_port(port)), timeout=max(0.1, float(timeout))
        )
        return "open"
    except (socket.timeout, TimeoutError):
        return "timeout"
    except ConnectionRefusedError:
        return "refused"
    except OSError as exc:
        code = getattr(exc, "winerror", None) or getattr(exc, "errno", None)
        if code in (61, 10061):
            return "refused"
        if code in (60, 10060, 110):
            return "timeout"
        return "error"
    except Exception:
        return "error"
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass


def probe_remote_access(host: str, rdp_port=3389, rcm_port=8866, timeout: float = 1.2) -> dict[str, str]:
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="RcmAccessProbe") as pool:
        futures = {
            "rdp": pool.submit(tcp_probe_state, host, normalized_rdp_port(rdp_port), timeout),
            "rcm": pool.submit(tcp_probe_state, host, int(rcm_port), timeout),
        }
        return {name: future.result() for name, future in futures.items()}


def _process_image_path(pid: int) -> tuple[str, str]:
    if not _IS_WIN:
        return ("", "not windows")
    handle = None
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(4096, False, int(pid))
        if not handle:
            return ("", f"OpenProcess error {ctypes.get_last_error()}")
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ("", f"QueryFullProcessImageName error {ctypes.get_last_error()}")
        return (buf.value, "")
    except Exception as exc:
        return ("", f"{type(exc).__name__}: {exc}")
    finally:
        if handle:
            try:
                ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(handle)
            except Exception:
                pass


def _norm_file_path(path: str) -> str:
    try:
        return os.path.normcase(os.path.abspath(path or ""))
    except Exception:
        return os.path.normcase(path or "")


def _is_real_sha(value: str) -> bool:
    return bool(value) and (not str(value).startswith("<sha unavailable"))


def _replacement_targets_from_processes() -> (
    tuple[Optional[list[int]], list[int], list[tuple[int, str]], str]
):
    pids, err = _rcm_process_pids_checked()
    if pids is None:
        return (None, [], [], f"could not list RCM processes: {err}")
    current = os.getpid()
    current_path = _norm_file_path(current_binary_path())
    current_sha = file_sha256(current_binary_path())
    have_current_sha = _is_real_sha(current_sha)
    stale: list[int] = []
    same: list[int] = []
    unknown: list[tuple[int, str]] = []
    notes: list[str] = []
    for pid in sorted(set(pids)):
        if pid == current:
            continue
        path, perr = _process_image_path(pid)
        if not path:
            unknown.append((pid, perr))
            notes.append(f"pid {pid}: path unavailable ({perr})")
            continue
        proc_sha = file_sha256(path)
        same_path = _norm_file_path(path) == current_path
        same_sha = have_current_sha and proc_sha == current_sha
        if same_path or same_sha:
            same.append(pid)
            notes.append(f"pid {pid}: current build ({path})")
        else:
            stale.append(pid)
            short = proc_sha[:12] if _is_real_sha(proc_sha) else proc_sha
            notes.append(f"pid {pid}: different binary sha={short} ({path})")
    return (stale, same, unknown, "; ".join(notes) or "no other RCM process")


def _rcm_process_pids() -> list[int]:
    pids, _err = _rcm_process_pids_checked()
    return pids or []


def _schedule_frozen_temp_cleanup(log: Optional[Callable[[str], None]] = None) -> bool:
    if not (_IS_WIN and getattr(sys, "frozen", False)):
        return False
    meipass = str(getattr(sys, "_MEIPASS", "") or "")
    if not meipass:
        return False
    try:
        target = os.path.abspath(meipass)
        temp_root = os.path.abspath(os.environ.get("TEMP", ""))
        if not temp_root or not target.startswith(temp_root + os.sep):
            return False
        if not os.path.basename(target).startswith("_MEI"):
            return False
        quoted = target.replace("'", "''")
        ps = f"$pidToWait={os.getpid()}; $path='{quoted}'; for($i=0; $i -lt 120; $i++){{ if(-not (Get-Process -Id $pidToWait -ErrorAction SilentlyContinue)){{ break }}; Start-Sleep -Milliseconds 250 }}; Start-Sleep -Milliseconds 500; Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue"
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )
        if callable(log):
            try:
                log("scheduled frozen temp cleanup")
            except Exception:
                pass
        return True
    except Exception as exc:
        if callable(log):
            try:
                log(f"frozen temp cleanup schedule failed: {exc}")
            except Exception:
                pass
        return False


def _cleanup_duplicate_rcm_processes(
    log: Optional[Callable[[str], None]] = None,
    wait_sec: float = 5.0,
    should_continue: Optional[Callable[[], bool]] = None,
    target_pids: Optional[list[int]] = None,
) -> tuple[bool, str]:
    if not _IS_WIN:
        return (True, "not windows")

    def keep_going() -> bool:
        if callable(should_continue):
            try:
                return bool(should_continue())
            except Exception:
                return False
        return True

    pids, err = _rcm_process_pids_checked()
    if pids is None:
        msg = f"could not list RCM processes: {err}"
        if callable(log):
            try:
                log("duplicate guard: " + msg)
            except Exception:
                pass
        return (False, msg)
    current = os.getpid()
    target_set = set((int(pid) for pid in target_pids)) if target_pids else None
    targets = sorted((pid for pid in pids if pid != current and (target_set is None or pid in target_set)))
    if not targets:
        return (True, "no duplicate RCM processes")

    def note(text: str):
        if callable(log):
            try:
                log(text)
            except Exception:
                pass

    note("duplicate guard: found extra RCM pid(s) " + ", ".join((str(pid) for pid in targets)))
    for pid in targets:
        if not keep_going():
            note("duplicate guard: cancelled")
            return (True, "duplicate guard cancelled")
        try:
            proc = subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=CREATE_NO_WINDOW,
                timeout=6,
            )
            if proc.returncode == 0:
                note(f"duplicate guard: requested stop for pid {pid}")
            else:
                msg = " ".join((proc.stdout or proc.stderr or "").split())
                note(f"duplicate guard: taskkill pid {pid} returned {proc.returncode} {msg[:160]}")
        except Exception as exc:
            note(f"duplicate guard: taskkill pid {pid} failed: {type(exc).__name__}: {exc}")
    deadline = time.monotonic() + max(0.5, wait_sec)
    remaining = []
    while time.monotonic() < deadline:
        if not keep_going():
            note("duplicate guard: cancelled")
            return (True, "duplicate guard cancelled")
        pids, err = _rcm_process_pids_checked()
        if pids is None:
            msg = f"could not verify duplicate cleanup: {err}"
            note("duplicate guard: " + msg)
            return (False, msg)
        remaining = sorted(
            (pid for pid in pids if pid != current and (target_set is None or pid in target_set))
        )
        if not remaining:
            break
        time.sleep(0.25)
    if remaining:
        msg = "duplicate RCM still running: " + ", ".join((str(pid) for pid in remaining))
        note("duplicate guard: " + msg)
        return (False, msg)
    msg = "closed duplicate RCM pid(s): " + ", ".join((str(pid) for pid in targets))
    note("duplicate guard: " + msg)
    return (True, msg)


def logical_cpus() -> int:
    return os.cpu_count() or 0


def settings_node_records(cfg: dict) -> list[dict]:
    overrides = cfg.get("node_overrides") or {}
    tailnet = cfg.get("_runtime_tailnet") or cfg.get("tailscale_cache") or []
    records = []
    for node in tailnet:
        if not isinstance(node, dict) or not node.get("ip"):
            continue
        extra = overrides.get(node["ip"])
        extra = extra if isinstance(extra, dict) else {}
        records.append(
            {
                "ip": node["ip"],
                "ts_name": node.get("ts_name") or node["ip"],
                "os": node.get("os") or "",
                "online": bool(node.get("online")),
                "agent": bool(node.get("agent", True)),
                "name": str(extra.get("name") or node.get("ts_name") or node["ip"]),
                "rdp_user": str(extra.get("rdp_user") or ""),
                "rdp_port": normalized_rdp_port(extra.get("rdp_port")),
                "hidden": bool(extra.get("hidden")),
            }
        )
    return records


def overrides_from_records(records, previous=None) -> dict:
    result = {ip: dict(v) for ip, v in (previous or {}).items() if isinstance(v, dict)}
    for rec in records or []:
        ip = str(rec.get("ip") or "").strip()
        if not ip:
            continue
        entry = {}
        name = str(rec.get("name") or "").strip()
        if name and name != str(rec.get("ts_name") or ""):
            entry["name"] = name
        rdp_user = str(rec.get("rdp_user") or "").strip()
        if rdp_user:
            entry["rdp_user"] = rdp_user
        port = normalized_rdp_port(rec.get("rdp_port"))
        if port != 3389:
            entry["rdp_port"] = port
        if rec.get("hidden"):
            entry["hidden"] = True
        if entry:
            result[ip] = entry
        else:
            result.pop(ip, None)
    return result


def rdp_targets(nodes) -> list[dict]:
    targets = []
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        if node.get("agent") is False:
            continue
        if not str(node.get("ip") or "").strip():
            continue
        if not str(node.get("rdp_user") or "").strip():
            continue
        targets.append(json.loads(json.dumps(node)))
    return targets


def controller_allowlist(configured_ips=None) -> list[str]:
    result = []
    for value in configured_ips or []:
        candidate = str(value or "").strip()
        try:
            candidate = str(ipaddress.ip_address(candidate))
        except ValueError:
            continue
        if candidate not in result:
            result.append(candidate)
    return result


def apply_operator_policy(cfg: dict, saved: dict) -> bool:
    if saved.get("operator_policy_revision") == OPERATOR_POLICY_REVISION:
        return False
    cfg["operator_policy_revision"] = OPERATOR_POLICY_REVISION
    return True


def resolve_local_ip(cfg: dict) -> str:
    configured = str((cfg.get("this") or {}).get("ip") or "auto").strip()
    if configured and configured != "auto":
        return configured
    for node in cfg.get("_runtime_tailnet") or cfg.get("tailscale_cache") or []:
        if isinstance(node, dict) and node.get("is_self") and node.get("ip"):
            return str(node["ip"])
    return local_ip_towards()


@dataclass
class NodeView:
    ip: str
    hostname: str
    alive: bool
    name: str = ""
    is_this: bool = False
    rdp_user: str = ""
    rdp_port: int = 3389
    os: str = ""
    agent: bool = True
    last_seen: str = ""
    temp_cpu_pkg: Optional[float] = None
    temp_cpu_max: Optional[float] = None
    temp_gpu: Optional[float] = None
    cpu_power_w: Optional[float] = None
    gpu_power_w: Optional[float] = None
    gpu_load_pct: Optional[float] = None
    temp_error: str = ""
    os_cpu_pct: Optional[float] = None
    ram_total_gb: Optional[float] = None
    ram_used_gb: Optional[float] = None
    ram_available_gb: Optional[float] = None
    ram_pct: Optional[float] = None
    disks: list[dict] = field(default_factory=list)
    disk_io_bps: Optional[float] = None
    disk_active: bool = False
    disk_error: str = ""
    net_down_bps: Optional[float] = None
    net_up_bps: Optional[float] = None
    ping_ms: Optional[float] = None
    net_down_total_bytes: Optional[float] = None
    net_up_total_bytes: Optional[float] = None
    metrics_uptime_sec: Optional[float] = None
    metrics_ts: Optional[float] = None
    metrics_age_sec: Optional[float] = None
    metrics_stale_sec: Optional[float] = None
    conn_label: str = ""
    conn_type: str = ""
    conn_name: str = ""
    conn_category: str = ""
    net_error: str = ""
    metrics_error: str = ""


@dataclass
class FleetView:
    nodes: list[NodeView] = field(default_factory=list)
    alive_nodes: int = 0
    tailnet_error: str = ""
    error: str = ""
    ts: float = 0.0
    stale: bool = False
    max_temp_c: Optional[float] = None
    max_temp_node: str = ""
    os_cpu_avg_pct: Optional[float] = None
    ram_total_gb: Optional[float] = None
    ram_used_gb: Optional[float] = None
    ram_pct: Optional[float] = None
    net_down_bps: Optional[float] = None
    net_up_bps: Optional[float] = None
    net_down_total_bytes: Optional[float] = None
    net_up_total_bytes: Optional[float] = None
    net_uptime_sec: Optional[float] = None


def _node_label_key(value) -> str:
    text = str(value or "").strip().lower()
    return re.sub("[\\W_]+", "", text)


def _node_view_rank(node: NodeView) -> tuple[int, int, int]:
    has_metrics = any(
        (
            value is not None
            for value in (node.temp_cpu_pkg, node.temp_cpu_max, node.os_cpu_pct, node.ram_pct, node.ping_ms)
        )
    )
    return (1 if node.alive else 0, 1 if has_metrics else 0, 1 if node.name else 0)


def _dedupe_node_views(nodes: list[NodeView]) -> list[NodeView]:
    winners: list[NodeView] = []
    key_to_index: dict[tuple[str, str], int] = {}

    def keys_for(node: NodeView) -> list[tuple[str, str]]:
        keys: list[tuple[str, str]] = []
        if node.ip:
            keys.append(("ip", node.ip))
        label = _node_label_key(node.name) or _node_label_key(node.hostname)
        if label:
            keys.append(("name", label))
        return keys

    for node in nodes:
        keys = keys_for(node)
        hit = None
        for key in keys:
            if key in key_to_index:
                hit = key_to_index[key]
                break
        if hit is None:
            hit = len(winners)
            winners.append(node)
        elif _node_view_rank(node) > _node_view_rank(winners[hit]):
            winners[hit] = node
        for key in keys:
            key_to_index[key] = hit
    return winners


AUTOSTART_TASK_NAME = "RCM sign-in"
_AUTOSTART_RUN_VALUE = "RayClusterManager"


def autostart_command() -> tuple[str, str]:
    if getattr(sys, "frozen", False):
        return (sys.executable, "")
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    exe = pyw if os.path.exists(pyw) else sys.executable
    return (exe, f'"{os.path.abspath(__file__)}"')


def autostart_task_script(enabled: bool, exe: str = "", args: str = "") -> str:

    def q(value: str) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    name = q(AUTOSTART_TASK_NAME)
    if not enabled:
        return f'Unregister-ScheduledTask -TaskName {name} -Confirm:$false -ErrorAction SilentlyContinue; if (Get-ScheduledTask -TaskName {name} -ErrorAction SilentlyContinue) {{ throw "not removed" }}'
    action = f"New-ScheduledTaskAction -Execute {q(exe)}"
    if args:
        action += f" -Argument {q(args)}"
    action += f" -WorkingDirectory {q(os.path.dirname(exe) or '.')}"
    return "\n".join(
        [
            "$ErrorActionPreference = 'Stop'",
            '$user = "$env:USERDOMAIN\\$env:USERNAME"',
            f"$a = {action}",
            "$t = New-ScheduledTaskTrigger -AtLogOn -User $user",
            "$p = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest",
            "$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew",
            f"Register-ScheduledTask -TaskName {name} -Action $a -Trigger $t -Principal $p -Settings $s -Force | Out-Null",
        ]
    )


def _run_powershell(script: str, timeout: float = 30.0) -> tuple[int, str]:
    import base64

    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-EncodedCommand",
            encoded,
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=CREATE_NO_WINDOW,
    )
    return (proc.returncode, (proc.stderr or proc.stdout or "").strip())


def _set_run_value(target: Optional[str]) -> None:
    import winreg

    key = winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, "Software\\Microsoft\\Windows\\CurrentVersion\\Run", 0, winreg.KEY_SET_VALUE
    )
    try:
        if target:
            winreg.SetValueEx(key, _AUTOSTART_RUN_VALUE, 0, winreg.REG_SZ, target)
        else:
            try:
                winreg.DeleteValue(key, _AUTOSTART_RUN_VALUE)
            except FileNotFoundError:
                pass
    finally:
        winreg.CloseKey(key)


def set_login_autostart(enabled: bool, runner=_run_powershell, run_value=_set_run_value) -> str:
    exe, args = autostart_command()
    code, detail = runner(autostart_task_script(enabled, exe, args))
    if not enabled:
        run_value(None)
        return (
            "off (task and Run value removed)"
            if code == 0
            else f"NOT off, the task is still there: {detail[:160]}"
        )
    if code == 0:
        run_value(None)
        return f"on via Task Scheduler '{AUTOSTART_TASK_NAME}' (no UAC prompt)"
    target = f'"{exe}"' + (f" {args}" if args else "")
    run_value(target)
    return f"task failed ({detail[:120]}); fell back to the Run value"


def _last_seen_age_sec(value) -> Optional[float]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        match = re.match("^(\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2})", text)
        if not match:
            return None
        stamp = datetime.fromisoformat(match.group(1) + "+00:00")
    return max(0.0, time.time() - stamp.timestamp())


def diagnose_fleet_state(view, metrics_open=True, rcm_count=1):
    if rcm_count and rcm_count > 1:
        return (
            "WARN",
            f"DIAG WARN {rcm_count} RCM processes on this PC",
            "NEXT Quit the extra RCM from the tray, or restart this PC.",
        )
    if not metrics_open:
        return (
            "WARN",
            "DIAG WARN local agent :8866 is closed",
            "NEXT Settings > Network > Check firewall, then restart RCM.",
        )
    if view is None or not view.nodes:
        return (
            "WAIT",
            "DIAG WAIT reading the Tailscale device list",
            "NEXT Make sure Tailscale is running and signed in.",
        )
    if view.tailnet_error:
        return (
            "WARN",
            "DIAG WARN Tailscale unavailable",
            f"NEXT Showing the last known list. {view.tailnet_error[:90]}",
        )
    offline = [n.name or n.hostname or n.ip for n in view.nodes if not n.alive]
    stale = [
        n.name or n.hostname or n.ip
        for n in view.nodes
        if n.alive and getattr(n, "metrics_stale_sec", None) is not None
    ]
    silent = [
        n.name or n.hostname or n.ip
        for n in view.nodes
        if n.alive
        and n.agent
        and (n.os_cpu_pct is None)
        and (n.temp_cpu_pkg is None)
        and (n.temp_cpu_max is None)
    ]
    online = f"PCs {view.alive_nodes}/{len(view.nodes)} online"
    if stale:
        return (
            "WARN",
            f"DIAG WARN metrics stale: {', '.join(stale[:3])}",
            "NEXT That PC's RCM agent stopped refreshing; restart RCM there.",
        )
    if silent:
        return (
            "WARN",
            f"DIAG WARN no RCM agent answer: {', '.join(silent[:3])}",
            "NEXT Start RCM on that PC or check its :8866 firewall rule.",
        )
    if offline:
        return ("OK", f"DIAG OK   {online}", f"NEXT Offline: {', '.join(offline[:4])}")
    return ("OK", f"DIAG OK   {online}", "NEXT All PCs online.")


def fleet_node_records(cfg: dict) -> list[dict]:
    tailnet = cfg.get("_runtime_tailnet")
    if not tailnet:
        tailnet = cfg.get("tailscale_cache") or []
    if not tailnet:
        host = socket.gethostname()
        tailnet = [
            {
                "ip": "127.0.0.1",
                "ts_name": host,
                "hostname": host,
                "dns_name": "",
                "os": "windows",
                "online": True,
                "agent": True,
                "last_seen": "",
                "is_self": True,
            }
        ]
    return tailscale_nodes.apply_overrides(
        [n for n in tailnet if isinstance(n, dict) and n.get("ip")], cfg.get("node_overrides") or {}
    )


class FleetMonitor(threading.Thread):
    _METRIC_SOFT_MISS_LIMIT = 2
    _METRIC_STALE_SEC = 8.0
    _METRIC_CACHE_FIELDS = (
        "temp_cpu_pkg",
        "temp_cpu_max",
        "temp_gpu",
        "temp_error",
        "cpu_power_w",
        "gpu_power_w",
        "gpu_load_pct",
        "os_cpu_pct",
        "ram_total_gb",
        "ram_used_gb",
        "ram_available_gb",
        "ram_pct",
        "disks",
        "disk_io_bps",
        "disk_active",
        "disk_error",
        "net_down_bps",
        "net_up_bps",
        "ping_ms",
        "net_down_total_bytes",
        "net_up_total_bytes",
        "metrics_uptime_sec",
        "metrics_ts",
        "metrics_age_sec",
        "metrics_stale_sec",
        "conn_label",
        "conn_type",
        "conn_name",
        "conn_category",
        "net_error",
        "metrics_error",
    )

    def __init__(self, cfg, on_update):
        super().__init__(daemon=True)
        self.cfg = cfg
        self.on_update = on_update
        self._stop_event = threading.Event()
        self._wake = threading.Event()
        self._metrics_cache: dict[str, dict] = {}
        self._metrics_fail_count: dict[str, int] = {}
        self._metrics_soft_miss_count: dict[str, int] = {}
        self._metrics_skip_until: dict[str, float] = {}
        self._metrics_remote_progress: dict[str, tuple[float, float]] = {}
        self._metrics_lock = threading.Lock()

    def stop(self):
        self._stop_event.set()
        self._wake.set()

    def poke(self):
        self._wake.set()

    def run(self):
        while not self._stop_event.is_set():
            try:
                view = self.fetch()
            except Exception as exc:
                view = FleetView(error=f"{type(exc).__name__}: {exc}", ts=time.time())
            if self._stop_event.is_set():
                break
            try:
                self.on_update(view)
            except Exception:
                pass
            self._wake.clear()
            self._wake.wait(timeout=max(0.5, float(self.cfg.get("poll_interval", 1.5))))

    def fetch(self) -> FleetView:
        view = FleetView(ts=time.time(), tailnet_error=str(self.cfg.get("_runtime_tailnet_error") or ""))
        this_ip = resolve_local_ip(self.cfg)
        nodes: list[NodeView] = []
        for rec in fleet_node_records(self.cfg):
            ip = str(rec.get("ip") or "")
            nodes.append(
                NodeView(
                    ip=ip,
                    hostname=str(rec.get("hostname") or rec.get("name") or ip),
                    alive=bool(rec.get("online")),
                    name=str(rec.get("name") or ""),
                    is_this=bool(rec.get("is_self")) or ip == this_ip,
                    rdp_user=str(rec.get("rdp_user") or ""),
                    rdp_port=normalized_rdp_port(rec.get("rdp_port")),
                    os=str(rec.get("os") or ""),
                    agent=bool(rec.get("agent", True)),
                    last_seen=str(rec.get("last_seen") or ""),
                )
            )
        nodes = _dedupe_node_views(nodes)
        nodes.sort(key=lambda n: (not n.is_this, not n.agent, not n.alive, (n.name or n.hostname).lower()))
        view.nodes = nodes
        metrics_enabled = self.cfg.get("metrics_enabled", True)
        temp_enabled = self.cfg.get("temp_enabled", True)
        if temp_enabled or metrics_enabled:
            self._enrich_metrics([n for n in nodes if n.agent])
            if temp_enabled:
                max_t = None
                max_n = ""
                for n in nodes:
                    v = n.temp_cpu_max if n.temp_cpu_max is not None else n.temp_cpu_pkg
                    if v is None:
                        continue
                    if max_t is None or v > max_t:
                        max_t = v
                        max_n = n.name or n.hostname or n.ip
                view.max_temp_c = max_t
                view.max_temp_node = max_n
            if metrics_enabled:
                self._compute_os_summary(view)
        view.alive_nodes = sum((1 for n in nodes if n.alive))
        return view

    def _compute_os_summary(self, view: FleetView):
        cpu_weighted = 0.0
        cpu_total = 0.0
        ram_used = 0.0
        ram_total = 0.0
        net_down_bps = 0.0
        net_up_bps = 0.0
        net_down_total = 0.0
        net_up_total = 0.0
        net_count = 0
        net_uptimes = []
        for n in view.nodes:
            if n.os_cpu_pct is not None:
                cpu_weighted += n.os_cpu_pct
                cpu_total += 1.0
            if n.ram_used_gb is not None and n.ram_total_gb:
                ram_used += n.ram_used_gb
                ram_total += n.ram_total_gb
            if n.net_down_bps is not None and n.net_up_bps is not None:
                net_down_bps += n.net_down_bps
                net_up_bps += n.net_up_bps
                if n.net_down_total_bytes is not None:
                    net_down_total += n.net_down_total_bytes
                if n.net_up_total_bytes is not None:
                    net_up_total += n.net_up_total_bytes
                if n.metrics_uptime_sec is not None:
                    net_uptimes.append(n.metrics_uptime_sec)
                net_count += 1
        if cpu_total > 0:
            view.os_cpu_avg_pct = cpu_weighted / cpu_total
        if ram_total > 0:
            view.ram_used_gb = ram_used
            view.ram_total_gb = ram_total
            view.ram_pct = ram_used / ram_total * 100.0
        if net_count > 0:
            view.net_down_bps = net_down_bps
            view.net_up_bps = net_up_bps
            view.net_down_total_bytes = net_down_total
            view.net_up_total_bytes = net_up_total
            if net_uptimes:
                view.net_uptime_sec = min(net_uptimes)

    def _enrich_metrics(self, nodes):
        port = int(self.cfg.get("temp_port", 8866))
        timeout = max(0.5, float(self.cfg.get("metrics_timeout_sec", 1.5)))
        targets = list(nodes)
        if not targets:
            return
        now = time.monotonic()
        ready = []
        for n in targets:
            self._apply_metric_cache(n)
            with self._metrics_lock:
                skip_until = self._metrics_skip_until.get(n.ip, 0.0)
            if skip_until > now:
                if not n.metrics_error:
                    n.metrics_error = "metrics backoff"
                continue
            ready.append(n)
        targets = ready
        if not targets:
            return
        threads = []
        for n in targets:
            t = threading.Thread(target=self._fetch_one_metrics, args=(n, port, timeout), daemon=True)
            t.start()
            threads.append(t)
        deadline = time.monotonic() + timeout + 0.3
        for t in threads:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            t.join(timeout=remaining)

    def _apply_metric_cache(self, node):
        with self._metrics_lock:
            cached = self._metrics_cache.get(node.ip)
            if not cached:
                return
            for key, value in cached.items():
                if key == "disks":
                    value = [dict(d) for d in value if isinstance(d, dict)]
                setattr(node, key, value)

    def _remember_metric_cache(self, node):
        data = {}
        for key in self._METRIC_CACHE_FIELDS:
            value = getattr(node, key, None)
            if key == "disks":
                value = [dict(d) for d in value or [] if isinstance(d, dict)]
            data[key] = value
        with self._metrics_lock:
            self._metrics_cache[node.ip] = data
            self._metrics_fail_count.pop(node.ip, None)
            self._metrics_soft_miss_count.pop(node.ip, None)
            self._metrics_skip_until.pop(node.ip, None)

    def _clear_metric_values(self, node):
        for key in self._METRIC_CACHE_FIELDS:
            if key == "disks":
                setattr(node, key, [])
            elif key in ("disk_active",):
                setattr(node, key, False)
            elif key in (
                "temp_error",
                "disk_error",
                "net_error",
                "metrics_error",
                "conn_label",
                "conn_type",
                "conn_name",
                "conn_category",
            ):
                setattr(node, key, "")
            else:
                setattr(node, key, None)

    def _metric_payload_age(self, node, payload, metric_ts):
        reported = _num_or_none(payload.get("metrics_age_sec"))
        now = time.monotonic()
        if reported is not None:
            age = max(0.0, reported)
            if metric_ts is not None:
                with self._metrics_lock:
                    self._metrics_remote_progress[node.ip] = (metric_ts, now)
            return age
        if metric_ts is None:
            return None
        with self._metrics_lock:
            previous = self._metrics_remote_progress.get(node.ip)
            if previous is None or abs(metric_ts - previous[0]) > 0.001:
                self._metrics_remote_progress[node.ip] = (metric_ts, now)
                return 0.0
            return max(0.0, now - previous[1])

    def _note_metric_failure(self, node):
        with self._metrics_lock:
            self._metrics_cache.pop(node.ip, None)
            self._metrics_soft_miss_count.pop(node.ip, None)
            count = self._metrics_fail_count.get(node.ip, 0) + 1
            self._metrics_fail_count[node.ip] = count
            backoff = min(30.0, max(5.0, 2.0 * count))
            self._metrics_skip_until[node.ip] = time.monotonic() + backoff

    def _note_metric_soft_miss(self, node, label):
        with self._metrics_lock:
            count = self._metrics_soft_miss_count.get(node.ip, 0) + 1
            self._metrics_soft_miss_count[node.ip] = count
            has_cache = node.ip in self._metrics_cache
        if count < self._METRIC_SOFT_MISS_LIMIT and has_cache:
            node.ping_ms = None
            node.temp_error = f"{label} (stale)"
            node.metrics_error = f"{label} (stale)"
            return
        self._clear_metric_values(node)
        node.temp_error = label
        node.metrics_error = label
        self._note_metric_failure(node)

    def _fetch_one_metrics(self, node, port, timeout):
        try:
            legacy_fallback = False
            host = "127.0.0.1" if getattr(node, "is_this", False) else node.ip
            if self.cfg.get("metrics_enabled", True):
                r = requests.get(f"http://{host}:{port}/metrics", timeout=timeout, allow_redirects=False)
            else:
                r = requests.get(f"http://{host}:{port}/temps", timeout=timeout, allow_redirects=False)
            if r.status_code == 404 and self.cfg.get("temp_enabled", True):
                legacy_fallback = True
                r = requests.get(f"http://{host}:{port}/temps", timeout=timeout, allow_redirects=False)
            if not r.ok:
                self._clear_metric_values(node)
                node.temp_error = f"HTTP {r.status_code}"
                node.metrics_error = f"HTTP {r.status_code}"
                self._note_metric_failure(node)
                return
            try:
                node.ping_ms = round(r.elapsed.total_seconds() * 1000.0, 1)
            except Exception:
                node.ping_ms = None
            d = r.json()
            if self.cfg.get("temp_enabled", True):
                node.temp_cpu_pkg = _temperature(d.get("cpu_pkg"))
                node.temp_cpu_max = _temperature(d.get("cpu_max"))
                node.temp_gpu = _temperature(d.get("gpu"))
                node.cpu_power_w = _num_or_none(d.get("cpu_power_w"))
                node.gpu_power_w = _num_or_none(d.get("gpu_power_w"))
                node.gpu_load_pct = _num_or_none(d.get("gpu_load_pct"))
                node.temp_error = d.get("error", "")
            else:
                node.temp_cpu_pkg = None
                node.temp_cpu_max = None
                node.temp_gpu = None
                node.cpu_power_w = None
                node.gpu_power_w = None
                node.gpu_load_pct = None
                node.temp_error = ""
            if self.cfg.get("metrics_enabled", True):
                metric_ts = _num_or_none(d.get("metrics_ts"))
                node.os_cpu_pct = _num_or_none(d.get("os_cpu_pct"))
                node.ram_total_gb = _num_or_none(d.get("ram_total_gb"))
                node.ram_used_gb = _num_or_none(d.get("ram_used_gb"))
                node.ram_available_gb = _num_or_none(d.get("ram_available_gb"))
                node.ram_pct = _num_or_none(d.get("ram_pct"))
                disks = d.get("disks")
                node.disks = disks if isinstance(disks, list) else []
                node.disk_io_bps = _num_or_none(d.get("disk_io_bps"))
                node.disk_active = bool(d.get("disk_active", False))
                node.disk_error = d.get("disk_error", "")
                node.net_down_bps = _num_or_none(d.get("net_down_bps"))
                node.net_up_bps = _num_or_none(d.get("net_up_bps"))
                node.net_down_total_bytes = _num_or_none(d.get("net_down_total_bytes"))
                node.net_up_total_bytes = _num_or_none(d.get("net_up_total_bytes"))
                node.metrics_uptime_sec = _num_or_none(d.get("metrics_uptime_sec"))
                node.metrics_ts = metric_ts
                node.metrics_stale_sec = None
                node.metrics_age_sec = self._metric_payload_age(node, d, metric_ts)
                node.conn_label = str(d.get("conn_label") or "")
                node.conn_type = str(d.get("conn_type") or "")
                node.conn_name = str(d.get("conn_name") or "")
                node.conn_category = str(d.get("conn_category") or "")
                node.net_error = d.get("net_error", "")
                node.metrics_error = d.get("metrics_error", "")
                if legacy_fallback and (not node.metrics_error):
                    node.metrics_error = "legacy /temps fallback"
                if (
                    not legacy_fallback
                    and node.metrics_age_sec is not None
                    and (node.metrics_age_sec > self._METRIC_STALE_SEC)
                ):
                    age = node.metrics_age_sec
                    node.metrics_stale_sec = age
                    node.metrics_ts = metric_ts
                    node.metrics_error = f"metrics stale {age:.1f}s"
            node.alive = True
            self._remember_metric_cache(node)
        except requests.Timeout:
            self._note_metric_soft_miss(node, "timeout")
        except Exception as exc:
            self._note_metric_soft_miss(node, f"{type(exc).__name__}")


class SettingsDialog(tk.Toplevel):
    _SURFACE = GRAY
    _CARD = GRAY
    _SIDEBAR = GRAY
    _BORDER = GRAY_DK
    _TEXT = BLACK
    _MUTED = GRAY_DKR
    _ACCENT = BLUE98
    _ACCENT_SOFT = GRAY_LT
    _DANGER = RED

    def __init__(self, master, cfg, on_save, on_credential_action=None):
        super().__init__(master)
        self.cfg = cfg
        self.on_save = on_save
        self.title("Settings")
        try:
            self._ui_scale = clamp_scaling(master.tk.call("tk", "scaling"))
        except Exception:
            self._ui_scale = AUTO_UI_SCALING_FLOOR
        self._install_settings_fonts()
        _dw, _dh = (840, 580)
        try:
            _dw = min(_dw, max(420, self.winfo_screenwidth() - 32))
            _dh = min(_dh, max(360, self.winfo_screenheight() - 72))
        except Exception:
            pass
        self.geometry(f"{_dw}x{_dh}")
        high_dpi_height = 480 + max(0, int(round((self._ui_scale - 2.5) * 60)))
        self.minsize(min(720, _dw), min(_dh, high_dpi_height))
        self.configure(bg=self._SURFACE)
        self.resizable(True, True)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.transient(master)
        self.grab_set()
        try:
            self.iconbitmap(resource_path("assets/icon.ico"))
        except Exception:
            pass
        self._node_rows: list = []
        self._node_records = settings_node_records(cfg)
        self._node_item_data = {}
        self._credential_callback = on_credential_action
        self._setup_settings_styles()
        body = tk.Frame(self, bg=self._SURFACE)
        body.grid(row=0, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        nav = tk.Frame(body, bg=self._SIDEBAR, bd=2, relief="groove")
        nav.grid(row=0, column=0, sticky="ew")
        tk.Label(
            nav,
            text="Settings:",
            bg=self._SIDEBAR,
            fg=self._TEXT,
            anchor="w",
            font=self._settings_font("bold"),
        ).pack(side="left", padx=(scaled_px(8, self._ui_scale), scaled_px(5, self._ui_scale)))
        nav_items = tk.Frame(nav, bg=self._SIDEBAR)
        nav_items.pack(side="left", pady=scaled_px(4, self._ui_scale))
        self._nav_buttons = []
        for index, (label, hint) in enumerate(
            (
                ("General", "This PC and startup"),
                ("Network", "Tailscale and firewall"),
                ("Monitoring", "Health thresholds"),
                ("Nodes & RDP", "Machines and access"),
                ("Cleanup", "Local process safety"),
                ("Help", "Guides in 5 languages"),
            )
        ):
            item = tk.Frame(nav_items, bg=self._SIDEBAR)
            item.grid(row=0, column=index, padx=(0, scaled_px(2, self._ui_scale)))
            item.columnconfigure(0, weight=1)
            indicator = tk.Frame(item, bg=self._SIDEBAR, height=scaled_px(2, self._ui_scale))
            indicator.grid(row=1, column=0, sticky="ew")
            button = tk.Button(
                item,
                text=label,
                command=lambda i=index: self._show_settings_section(i),
                bg=self._SIDEBAR,
                fg=self._TEXT,
                activebackground=self._ACCENT_SOFT,
                activeforeground=self._ACCENT,
                relief="raised",
                bd=2,
                highlightthickness=0,
                anchor="center",
                cursor="hand2",
                font=self._settings_font("default"),
                padx=scaled_px(4, self._ui_scale),
                pady=scaled_px(1, self._ui_scale),
            )
            button.grid(row=0, column=0, sticky="ew")
            self._nav_buttons.append((item, indicator, button))
        for _item, _indicator, button in self._nav_buttons:
            button.configure(font=self._settings_font("bold"))
        self.update_idletasks()
        nav_width = nav.winfo_reqwidth()
        if nav_width > self.winfo_screenwidth() - 32:
            for index, (item, _indicator, _button) in enumerate(self._nav_buttons):
                item.grid_configure(row=index // 3, column=index % 3)
            self.update_idletasks()
            nav_width = nav.winfo_reqwidth()
        for _item, _indicator, button in self._nav_buttons:
            button.configure(font=self._settings_font("default"))
        self.minsize(max(min(720, _dw), nav_width), min(_dh, high_dpi_height))
        pages = tk.Frame(body, bg=self._SURFACE)
        pages.grid(row=1, column=0, sticky="nsew")
        pages.columnconfigure(0, weight=1)
        pages.rowconfigure(0, weight=1)
        self._settings_pages = []
        self._settings_page_hosts = []
        self._settings_canvases = []
        self._settings_scrollbars = []
        self._settings_canvas_windows = []
        page_specs = (
            ("General", "This PC, startup behavior, and display scaling"),
            ("Network", "Tailscale device list and RCM firewall"),
            ("Monitoring", "Temperature, power and system usage display"),
            ("Nodes & RDP", "Node list, RDP accounts, and credentials"),
            ("Cleanup", "Local process review and safe termination"),
            ("Help", "Complete operating guide in your language"),
        )
        for page_index, (title, subtitle) in enumerate(page_specs):
            host = tk.Frame(pages, bg=self._SURFACE)
            host.grid(row=0, column=0, sticky="nsew")
            host.columnconfigure(0, weight=1)
            host.rowconfigure(0, weight=1)
            canvas = tk.Canvas(host, bg=self._SURFACE, bd=0, relief="flat", highlightthickness=0)
            scrollbar = tk.Scrollbar(host, orient="vertical", command=canvas.yview)
            canvas.configure(yscrollcommand=scrollbar.set)
            canvas.grid(row=0, column=0, sticky="nsew")
            page = tk.Frame(
                canvas,
                bg=self._SURFACE,
                padx=scaled_px(14, self._ui_scale),
                pady=scaled_px(10, self._ui_scale),
            )
            canvas_window = canvas.create_window((0, 0), window=page, anchor="nw")
            page.columnconfigure(0, weight=1)
            page_header = tk.Frame(page, bg=self._SURFACE)
            page_header.pack(fill="x", pady=(0, scaled_px(8, self._ui_scale)))
            tk.Label(
                page_header,
                text=title,
                bg=self._SURFACE,
                fg=self._TEXT,
                anchor="w",
                font=self._settings_font("bold"),
            ).pack(side="left")
            tk.Label(
                page_header,
                text=f" - {subtitle}",
                bg=self._SURFACE,
                fg=self._MUTED,
                anchor="w",
                font=self._settings_font("small"),
            ).pack(side="left", padx=(scaled_px(3, self._ui_scale), 0))
            self._settings_page_hosts.append(host)
            self._settings_canvases.append(canvas)
            self._settings_scrollbars.append(scrollbar)
            self._settings_canvas_windows.append(canvas_window)
            self._settings_pages.append(page)
            page.bind("<Configure>", lambda _e, i=page_index: self._sync_settings_page(i))
            canvas.bind("<Configure>", lambda _e, i=page_index: self._sync_settings_page(i))
        general = self._settings_pages[0]
        general_grid = tk.Frame(general, bg=self._SURFACE)
        general_grid.pack(fill="both", expand=True)
        stacked_settings = False
        self._settings_stacked = stacked_settings
        stacked_network = False
        for column in (0, 1):
            general_grid.columnconfigure(column, weight=1, uniform="general")
        general_grid.rowconfigure(1, weight=1)
        pc_pos = (0, 0)
        behavior_pos = (1, 0) if stacked_settings else (0, 1)
        pc = self._card(
            general_grid,
            "This PC",
            "How this PC is identified on the tailnet.",
            *pc_pos,
            columnspan=2 if stacked_settings else 1,
        )
        self.e_this_ip = self._field(pc, "Tailscale IP:", (cfg.get("this") or {}).get("ip", "auto"), 0)
        tk.Label(
            pc,
            text="auto = read from Tailscale",
            bg=self._CARD,
            fg=self._MUTED,
            font=self._settings_font("small"),
        ).grid(row=1, column=0, columnspan=2, sticky="w")
        behavior = self._card(
            general_grid,
            "Startup & shutdown",
            "Choose what RCM does automatically.",
            *behavior_pos,
            columnspan=2 if stacked_settings else 1,
        )
        self.cmb_close = tk.StringVar(value="tray")
        self.var_login = tk.BooleanVar(value=cfg.get("autostart_login", False))
        self._checkbutton(behavior, "Launch RCM at Windows sign-in", self.var_login).pack(
            anchor="w", pady=(0, scaled_px(7, self._ui_scale))
        )
        tk.Label(
            behavior,
            text="Window X sends RCM to the tray.",
            bg=self._CARD,
            fg=self._MUTED,
            justify="left",
            font=self._settings_font("small"),
        ).pack(anchor="w", pady=(scaled_px(4, self._ui_scale), 0))
        display = self._card(
            general_grid,
            "Display scaling",
            "Control sizing on high-DPI and remote displays.",
            2 if stacked_settings else 1,
            0,
            columnspan=2,
            sticky="new",
        )
        self.var_ui_scale_mode = self._optionmenu(
            display, "DPI mode:", ["stable", "windows"], cfg.get("ui_scale_mode", "stable"), 0
        )
        self.e_ui_scaling = self._field(display, "Stable scale:", cfg.get("ui_scaling", "auto"), 1)
        self._general_grid = general_grid
        self._general_pc_card = pc.master
        self._general_behavior_card = behavior.master
        self._general_display_card = display.master
        self._general_page_stacked = False
        tk.Label(
            display,
            text="Recommended: stable + auto  ·  Manual range: 1.33-3.00",
            bg=self._CARD,
            fg=self._MUTED,
            font=self._settings_font("small"),
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(scaled_px(5, self._ui_scale), 0))
        network_page = self._settings_pages[1]
        network_grid = tk.Frame(network_page, bg=self._SURFACE)
        network_grid.pack(fill="both", expand=True)
        for column in (0, 1):
            network_grid.columnconfigure(column, weight=1, uniform="network")
        tailnet = self._card(
            network_grid,
            "Tailscale devices",
            "The node list comes from Tailscale. Add or remove PCs in the Tailscale admin console.",
            0,
            0,
            columnspan=2 if stacked_network else 1,
        )
        self.e_poll = self._field(tailnet, "Metrics refresh (sec):", cfg.get("poll_interval", 1.5), 0)
        self.e_ts_poll = self._field(
            tailnet, "Device list refresh (sec):", cfg.get("tailscale_poll_sec", 30.0), 1
        )
        self.e_ts_os = self._field(
            tailnet, "Device types:", ", ".join(cfg.get("tailscale_os_filter") or []), 2
        )
        tk.Label(
            tailnet,
            text="e.g. windows, linux  ·  empty = every device",
            bg=self._CARD,
            fg=self._MUTED,
            font=self._settings_font("small"),
        ).grid(row=3, column=0, columnspan=2, sticky="w")
        firewall = self._card(
            network_grid,
            "Firewall",
            "Inbound rules RCM needs on the Tailscale adapter.",
            1 if stacked_network else 0,
            0 if stacked_network else 1,
            columnspan=2 if stacked_network else 1,
            sticky="new",
        )
        tk.Label(
            firewall,
            text="RCM agent 8866",
            bg=self._CARD,
            fg=self._MUTED,
            justify="left",
            font=self._settings_font("small"),
            wraplength=310,
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        self._button(firewall, "Check firewall", self._firewall_check).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(scaled_px(10, self._ui_scale), 0)
        )
        self._network_grid = network_grid
        self._network_tailnet_card = tailnet.master
        self._network_firewall_card = firewall.master
        self._network_page_stacked = False
        monitor = self._settings_pages[2]
        monitor_grid = tk.Frame(monitor, bg=self._SURFACE)
        monitor_grid.pack(fill="both", expand=True)
        for column in (0, 1):
            monitor_grid.columnconfigure(column, weight=1, uniform="monitor")
        temp = self._card(
            monitor_grid,
            "Temperature & power",
            "Sensor endpoint and temperature thresholds.",
            0,
            0,
            columnspan=2 if stacked_settings else 1,
        )
        self.var_temp_en = tk.BooleanVar(value=cfg.get("temp_enabled", True))
        self._checkbutton(temp, "Enable temperature and power monitoring", self.var_temp_en).grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        self.e_temp_warn = self._field(temp, "Warning °C:", cfg.get("temp_warn_c", 80), 1)
        self.e_temp_crit = self._field(temp, "Critical °C:", cfg.get("temp_critical_c", 100), 2)
        self.e_temp_port = self._field(temp, "Endpoint port:", cfg.get("temp_port", 8866), 3)
        self.e_temp_poll = self._field(temp, "Poll interval (sec):", cfg.get("temp_poll_sec", 2.0), 4)
        metrics = self._card(
            monitor_grid,
            "System metrics",
            "CPU, memory, disk, and diagnostic display.",
            1 if stacked_settings else 0,
            0 if stacked_settings else 1,
            columnspan=2 if stacked_settings else 1,
        )
        self.var_metrics_en = tk.BooleanVar(value=cfg.get("metrics_enabled", True))
        self._checkbutton(metrics, "Show CPU, RAM, and disk information", self.var_metrics_en).grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        self.e_os_cpu_warn = self._field(metrics, "CPU warning %:", cfg.get("os_cpu_warn_pct", 80), 1)
        self.e_os_cpu_crit = self._field(metrics, "CPU critical %:", cfg.get("os_cpu_critical_pct", 95), 2)
        self.e_ram_warn = self._field(metrics, "RAM warning %:", cfg.get("ram_warn_pct", 85), 3)
        self.e_ram_crit = self._field(metrics, "RAM critical %:", cfg.get("ram_critical_pct", 95), 4)
        self.var_diag_font = self._optionmenu(
            metrics, "Diagnostic font:", DIAG_FONT_CHOICES, cfg.get("diagnostic_font", "Consolas"), 5
        )
        self._monitor_grid = monitor_grid
        self._monitor_temperature_card = temp.master
        self._monitor_metrics_card = metrics.master
        self._monitor_page_stacked = False
        nodes_page = self._settings_pages[3]
        nodes_body = tk.Frame(nodes_page, bg=self._SURFACE)
        nodes_body.pack(fill="both", expand=True)
        nodes_body.columnconfigure(0, weight=1)
        nodes_body.rowconfigure(1, weight=1, minsize=scaled_px(42, self._ui_scale))
        self._nodes_body = nodes_body
        notice = tk.Frame(nodes_body, bg=self._ACCENT_SOFT, bd=1, relief="sunken", highlightthickness=0)
        notice.grid(row=0, column=0, sticky="ew", pady=(0, scaled_px(6, self._ui_scale)))
        tk.Label(
            notice,
            text="Devices come from Tailscale. Here you only rename, set the RDP account, or hide one. Credentials use Windows Credential Manager.",
            bg=self._ACCENT_SOFT,
            fg=self._TEXT,
            anchor="w",
            justify="left",
            font=self._settings_font("small"),
            wraplength=600,
        ).pack(fill="x", padx=scaled_px(8, self._ui_scale), pady=scaled_px(5, self._ui_scale))
        tree_wrap = tk.Frame(
            nodes_body, bg=self._BORDER, highlightthickness=1, highlightbackground=self._BORDER
        )
        tree_wrap.grid(row=1, column=0, sticky="nsew")
        tree_wrap.columnconfigure(0, weight=1)
        tree_wrap.rowconfigure(0, weight=1)
        columns = ("name", "ip", "os", "status", "rdp", "port", "credential")
        style = ttk.Style(self)
        style.configure(
            "Settings.Treeview",
            rowheight=scaled_px(22, self._ui_scale),
            font=self._settings_font("default"),
            background=WHITE,
            fieldbackground=WHITE,
            foreground=BLACK,
            borderwidth=0,
        )
        style.map(
            "Settings.Treeview", background=[("selected", self._ACCENT)], foreground=[("selected", WHITE)]
        )
        style.configure(
            "Settings.Treeview.Heading",
            font=self._settings_font("bold"),
            background=self._CARD,
            foreground=self._TEXT,
            relief="raised",
            padding=scaled_px(5, self._ui_scale),
        )
        self.nodes_tree = ttk.Treeview(
            tree_wrap,
            columns=columns,
            show="headings",
            selectmode="browse",
            style="Settings.Treeview",
            height=4,
        )
        headings = {
            "name": "Name",
            "ip": "Tailscale IP",
            "os": "OS",
            "status": "Status",
            "rdp": "RDP account",
            "port": "Port",
            "credential": "Credential",
        }
        widths = {"name": 105, "ip": 120, "os": 70, "status": 80, "rdp": 155, "port": 55, "credential": 90}
        heading_font = tkfont.Font(root=self, font=self._settings_font("bold"))
        for col in columns:
            self.nodes_tree.heading(col, text=headings[col])
            column_width = max(
                scaled_px(widths[col], self._ui_scale),
                heading_font.measure(headings[col]) + scaled_px(20, self._ui_scale),
            )
            self.nodes_tree.column(
                col,
                width=column_width,
                minwidth=scaled_px(55, self._ui_scale),
                stretch=col in ("name", "rdp"),
            )
        tree_y = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.nodes_tree.yview)
        tree_x = ttk.Scrollbar(tree_wrap, orient="horizontal", command=self.nodes_tree.xview)
        self.nodes_tree_y = tree_y
        self.nodes_tree_x = tree_x
        self.nodes_tree.configure(
            yscrollcommand=self._nodes_yview_changed, xscrollcommand=self._nodes_xview_changed
        )
        self.nodes_tree.grid(row=0, column=0, sticky="nsew")
        tree_y.grid(row=0, column=1, sticky="ns")
        tree_x.grid(row=1, column=0, sticky="ew")
        tree_y.grid_remove()
        tree_x.grid_remove()
        self.nodes_tree.bind(
            "<Configure>", lambda _event: self.after_idle(self._refresh_node_scrollbars), add="+"
        )
        self.nodes_tree.bind("<Double-1>", lambda _e: self._edit_selected_node())
        self.nodes_tree.bind("<<TreeviewSelect>>", lambda _e: self._sync_node_buttons())
        node_actions = tk.Frame(nodes_body, bg=self._SURFACE)
        node_actions.grid(row=2, column=0, sticky="ew", pady=(scaled_px(6, self._ui_scale), 0))
        node_actions.columnconfigure(0, weight=1)
        local_actions = tk.Frame(node_actions, bg=self._SURFACE)
        local_actions.grid(row=0, column=0, sticky="w")
        self.btn_node_edit = self._button(local_actions, "Edit", self._edit_selected_node, primary=True)
        self.btn_node_edit.pack(side="left")
        self._button(local_actions, "Help / Add a PC", self._show_new_pc_guide).pack(
            side="left", padx=(scaled_px(6, self._ui_scale), 0)
        )
        credential_actions = tk.Frame(node_actions, bg=self._SURFACE)
        credential_actions.grid(row=1, column=0, sticky="e", pady=(scaled_px(5, self._ui_scale), 0))
        self._node_local_actions = local_actions
        self._node_credential_actions = credential_actions
        self.btn_credential_delete = self._button(
            credential_actions, "Delete credential", lambda: self._credential_action("delete")
        )
        self.btn_credential_delete.pack(side="right")
        self._populate_node_tree()
        self._sync_node_buttons()
        cleanup_page = self._settings_pages[4]
        cleanup_grid = tk.Frame(cleanup_page, bg=self._SURFACE)
        cleanup_grid.pack(fill="both", expand=True)
        for column in (0, 1):
            cleanup_grid.columnconfigure(column, weight=1)
        cleanup_cfg = cfg.get("process_cleanup", {})
        if not isinstance(cleanup_cfg, dict):
            cleanup_cfg = {}
        timing = self._card(
            cleanup_grid, "Scan timing", "Sampling time and post-end verification wait.", 0, 0
        )
        self.e_cleanup_sample = self._field(
            timing, "Scan sample (sec):", cleanup_cfg.get("sample_sec", 8.0), 0
        )
        self.e_cleanup_grace = self._field(
            timing, "End grace period (sec):", cleanup_cfg.get("grace_sec", 3.0), 1
        )
        self.e_cleanup_sample.configure(width=14)
        self.e_cleanup_grace.configure(width=14)
        tk.Label(
            timing,
            text="Defaults: 8s scan · 3s grace",
            bg=self._CARD,
            fg=self._MUTED,
            anchor="w",
            justify="left",
            font=self._settings_font("small"),
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(scaled_px(5, self._ui_scale), 0))
        safety = self._card(cleanup_grid, "Safety model", "Conservative, local-only process review.", 0, 1)
        tk.Label(
            safety,
            text="Recommended: selected automatically.\nReview: requires manual selection.\nProtected: can never be selected.\n\nBefore ending, RCM rechecks the exact PID, start time, executable, command identity, and live safety state.",
            bg=self._CARD,
            fg=self._TEXT,
            anchor="nw",
            justify="left",
            font=self._settings_font("default"),
            wraplength=310,
        ).grid(row=0, column=0, columnspan=2, sticky="new")
        self._cleanup_grid = cleanup_grid
        self._cleanup_timing_card = timing.master
        self._cleanup_safety_card = safety.master
        self._cleanup_page_stacked = False
        help_page = self._settings_pages[5]
        help_toolbar = tk.Frame(help_page, bg=self._SURFACE)
        help_toolbar.pack(fill="x", pady=(0, scaled_px(10, self._ui_scale)))
        tk.Label(
            help_toolbar,
            text="Language:",
            bg=self._SURFACE,
            fg=self._TEXT,
            font=self._settings_font("default"),
        ).pack(side="left")
        self.var_help_language = tk.StringVar(value="English")
        help_languages = ("English", "한국어", "日本語", "Español", "中文")
        self.cmb_help_language = tk.OptionMenu(
            help_toolbar,
            self.var_help_language,
            *help_languages,
            command=lambda _value: self._refresh_help_text(),
        )
        self.cmb_help_language.configure(
            width=14,
            anchor="w",
            bg=self._CARD,
            fg=self._TEXT,
            activebackground=self._ACCENT_SOFT,
            activeforeground=self._TEXT,
            relief="raised",
            bd=2,
            highlightthickness=0,
            font=self._settings_font("default"),
            padx=scaled_px(4, self._ui_scale),
            pady=scaled_px(1, self._ui_scale),
        )
        self.cmb_help_language["menu"].configure(font=self._settings_font("default"))
        self.cmb_help_language.pack(side="left", padx=(scaled_px(8, self._ui_scale), 0))
        self._button(help_toolbar, "Copy help", self._copy_help_text).pack(side="right")
        tk.Label(
            help_page,
            text="Only Help content changes language. The application interface remains English.",
            bg=self._SURFACE,
            fg=self._MUTED,
            anchor="w",
            justify="left",
            font=self._settings_font("small"),
        ).pack(fill="x", pady=(0, scaled_px(8, self._ui_scale)))
        help_wrap = tk.Frame(help_page, bg=self._BORDER, bd=1, relief="sunken")
        help_wrap.pack(fill="both", expand=True)
        help_scroll = tk.Scrollbar(help_wrap, orient="vertical")
        self.help_text = tk.Text(
            help_wrap,
            wrap="word",
            relief="flat",
            bd=0,
            bg=WHITE,
            fg=BLACK,
            font=self._settings_font("default"),
            height=10,
            padx=scaled_px(14, self._ui_scale),
            pady=scaled_px(12, self._ui_scale),
            yscrollcommand=help_scroll.set,
        )
        help_scroll.configure(command=self.help_text.yview)
        help_scroll.pack(side="right", fill="y")
        self.help_text.pack(side="left", fill="both", expand=True)
        self._refresh_help_text()
        self._active_settings_section = 0
        self._show_settings_section(0)
        bar = tk.Frame(body, bg=self._CARD, highlightthickness=1, highlightbackground=self._BORDER)
        bar.grid(row=2, column=0, sticky="ew")
        self.error_lbl = tk.Label(
            bar,
            text="",
            bg=self._CARD,
            fg=self._DANGER,
            anchor="w",
            justify="left",
            height=2,
            wraplength=scaled_px(320, self._ui_scale),
            font=self._settings_font("small"),
        )
        self.error_lbl.pack(side="left", fill="x", expand=True, padx=scaled_px(24, self._ui_scale))
        save_button = self._button(bar, "Save changes", self._save, primary=True, default="active")
        save_button.pack(
            side="right",
            padx=(scaled_px(8, self._ui_scale), scaled_px(24, self._ui_scale)),
            pady=scaled_px(14, self._ui_scale),
        )
        cancel_button = self._button(bar, "Cancel", self.destroy)
        cancel_button.pack(side="right")
        self._settings_action_bar = bar
        self._settings_action_buttons = (save_button, cancel_button)
        self._settings_error_full = ""
        bar.bind("<Configure>", self._fit_settings_error)
        self.error_lbl.bind("<Button-1>", self._show_settings_error)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Control-s>", lambda _e: self._save())
        for index in range(6):
            self.bind(f"<Control-Key-{index + 1}>", lambda _e, i=index: self._show_settings_section(i))

    def _install_settings_fonts(self):
        roles = {
            "default": ("RCMDefaultFont", "Tahoma", 8, "normal"),
            "bold": ("RCMBoldFont", "Tahoma", 8, "bold"),
            "value": ("RCMValueFont", "Tahoma", 9, "bold"),
            "small": ("RCMSmallFont", "Tahoma", 7, "normal"),
            "mono": ("RCMMonoFont", "Consolas", 9, "normal"),
        }
        existing = set(tkfont.names(self))
        self._settings_fonts = {}
        for role, (shared, family, size, weight) in roles.items():
            if shared in existing:
                self._settings_fonts[role] = shared
                continue
            fallback = f"RCMSettings{role.title()}Font"
            try:
                font = tkfont.Font(root=self, name=fallback, exists=True)
            except tk.TclError:
                font = tkfont.Font(root=self, name=fallback)
            font.configure(family=family, size=size, weight=weight)
            self._settings_fonts[role] = fallback

    def _settings_font(self, role):
        return self._settings_fonts.get(role, self._settings_fonts["default"])

    def _place_settings_card(self, card, row, column, columnspan=1, rowspan=1, sticky="nsew"):
        gap = scaled_px(6, self._ui_scale)
        card.grid_configure(
            row=row,
            column=column,
            columnspan=columnspan,
            rowspan=rowspan,
            sticky=sticky,
            padx=(0 if column == 0 else gap, 0 if column > 0 else gap),
            pady=(0, scaled_px(7, self._ui_scale)),
        )

    def _fit_settings_error(self, _event=None):
        try:
            occupied = sum((button.winfo_reqwidth() for button in self._settings_action_buttons))
            occupied += scaled_px(96, self._ui_scale)
            available = max(
                scaled_px(120, self._ui_scale), self._settings_action_bar.winfo_width() - occupied
            )
            self.error_lbl.configure(wraplength=available)
            self._render_settings_error(available)
        except (AttributeError, tk.TclError):
            pass

    def _render_settings_error(self, available):
        full = getattr(self, "_settings_error_full", "")
        compact = " ".join(full.split())
        if not compact:
            self.error_lbl.configure(text="", cursor="")
            return
        font = tkfont.Font(root=self, font=self._settings_font("small"))
        suffix = " ... (click for details)"
        budget = max(1, int(available) * 2 - font.measure(suffix))
        if font.measure(compact) <= int(available) * 2:
            shown = compact
        else:
            lo, hi = (0, len(compact))
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if font.measure(compact[:mid]) <= budget:
                    lo = mid
                else:
                    hi = mid - 1
            shown = compact[:lo].rstrip() + suffix
        self.error_lbl.configure(text=shown, cursor="hand2" if shown != compact else "")

    def _set_settings_error(self, message):
        self._settings_error_full = str(message or "")
        self._fit_settings_error()

    def _show_settings_error(self, _event=None):
        full = getattr(self, "_settings_error_full", "")
        if full and " ".join(full.split()) != self.error_lbl.cget("text"):
            messagebox.showerror("Settings validation", full, parent=self)

    def _sync_settings_page(self, index):
        if not 0 <= int(index) < len(self._settings_pages):
            return
        page = self._settings_pages[index]
        canvas = self._settings_canvases[index]
        scrollbar = self._settings_scrollbars[index]
        window_id = self._settings_canvas_windows[index]
        try:
            width = max(1, canvas.winfo_width())
            grid_width = max(1, width - 2 * scaled_px(14, self._ui_scale))
            gap = 2 * scaled_px(6, self._ui_scale)
            layout_changed = False
            if index == 0 and hasattr(self, "_general_grid"):
                stack = (
                    self._general_pc_card.winfo_reqwidth()
                    + self._general_behavior_card.winfo_reqwidth()
                    + gap
                    > grid_width
                )
                if stack != self._general_page_stacked:
                    self._general_page_stacked = stack
                    if stack:
                        self._place_settings_card(self._general_pc_card, 0, 0, 2)
                        self._place_settings_card(self._general_behavior_card, 1, 0, 2)
                        self._place_settings_card(self._general_display_card, 2, 0, 2, sticky="new")
                    else:
                        self._place_settings_card(self._general_pc_card, 0, 0)
                        self._place_settings_card(self._general_behavior_card, 0, 1)
                        self._place_settings_card(self._general_display_card, 1, 0, 2, sticky="new")
                    layout_changed = True
            elif index == 1 and hasattr(self, "_network_grid"):
                stack = (
                    self._network_tailnet_card.winfo_reqwidth()
                    + self._network_firewall_card.winfo_reqwidth()
                    + gap
                    > grid_width
                )
                if stack != self._network_page_stacked:
                    self._network_page_stacked = stack
                    if stack:
                        self._place_settings_card(self._network_tailnet_card, 0, 0, 2)
                        self._place_settings_card(self._network_firewall_card, 1, 0, 2, sticky="new")
                    else:
                        self._place_settings_card(self._network_tailnet_card, 0, 0)
                        self._place_settings_card(self._network_firewall_card, 0, 1, sticky="new")
                    layout_changed = True
            elif index == 2 and hasattr(self, "_monitor_grid"):
                stack = (
                    self._monitor_temperature_card.winfo_reqwidth()
                    + self._monitor_metrics_card.winfo_reqwidth()
                    + gap
                    > grid_width
                )
                if stack != self._monitor_page_stacked:
                    self._monitor_page_stacked = stack
                    if stack:
                        self._place_settings_card(self._monitor_temperature_card, 0, 0, 2)
                        self._place_settings_card(self._monitor_metrics_card, 1, 0, 2)
                    else:
                        self._place_settings_card(self._monitor_temperature_card, 0, 0)
                        self._place_settings_card(self._monitor_metrics_card, 0, 1)
                    layout_changed = True
            if index == 4 and hasattr(self, "_cleanup_grid"):
                side_required = (
                    self._cleanup_timing_card.winfo_reqwidth()
                    + self._cleanup_safety_card.winfo_reqwidth()
                    + gap
                )
                stack = side_required > grid_width
                if stack != self._cleanup_page_stacked:
                    self._cleanup_page_stacked = stack
                    if stack:
                        self._cleanup_timing_card.grid_configure(row=0, column=0, columnspan=2)
                        self._cleanup_safety_card.grid_configure(row=1, column=0, columnspan=2)
                    else:
                        self._cleanup_timing_card.grid_configure(row=0, column=0, columnspan=1)
                        self._cleanup_safety_card.grid_configure(row=0, column=1, columnspan=1)
                    layout_changed = True
            if layout_changed:
                self.after_idle(lambda i=index: self._sync_settings_page(i))
                return
            viewport_h = max(1, canvas.winfo_height())
            requested_h = max(1, page.winfo_reqheight())
            tolerance = scaled_px(18, self._ui_scale)
            owns_inner_scroll = index in (3, 5)
            needs_scroll = not owns_inner_scroll and requested_h > viewport_h + tolerance
            content_h = requested_h if needs_scroll else viewport_h
            canvas.itemconfigure(window_id, width=width, height=content_h)
            canvas.configure(scrollregion=(0, 0, width, content_h))
            if needs_scroll:
                if not scrollbar.winfo_ismapped():
                    scrollbar.grid(row=0, column=1, sticky="ns")
            else:
                if scrollbar.winfo_ismapped():
                    scrollbar.grid_remove()
                canvas.yview_moveto(0.0)
        except tk.TclError:
            pass

    def _setup_settings_styles(self):
        style = ttk.Style(self)
        style.configure("Settings.TCombobox", font=self._settings_font("default"), padding=0)

    def _card(self, parent, title, description, row, column, columnspan=1, rowspan=1, sticky="nsew"):
        card = tk.LabelFrame(
            parent,
            text=f" {title} ",
            bg=self._CARD,
            fg=self._TEXT,
            bd=2,
            relief="groove",
            font=self._settings_font("default"),
            padx=scaled_px(8, self._ui_scale),
            pady=scaled_px(6, self._ui_scale),
        )
        card.grid(
            row=row,
            column=column,
            columnspan=columnspan,
            rowspan=rowspan,
            sticky=sticky,
            padx=(
                0 if column == 0 else scaled_px(6, self._ui_scale),
                0 if column > 0 else scaled_px(6, self._ui_scale),
            ),
            pady=(0, scaled_px(7, self._ui_scale)),
        )
        tk.Label(
            card,
            text=description,
            bg=self._CARD,
            fg=self._MUTED,
            anchor="w",
            justify="left",
            font=self._settings_font("small"),
            wraplength=310,
        ).pack(fill="x", pady=(0, scaled_px(5, self._ui_scale)))
        form = tk.Frame(card, bg=self._CARD)
        form.pack(fill="both", expand=True)
        form.columnconfigure(1, weight=0)
        return form

    def _button(self, parent, text, command, primary=False, **kwargs):
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=self._CARD,
            fg=self._TEXT,
            activebackground=self._ACCENT_SOFT,
            activeforeground=self._TEXT,
            relief="raised",
            bd=2,
            highlightthickness=0,
            font=self._settings_font("bold") if primary else self._settings_font("default"),
            padx=scaled_px(6, self._ui_scale),
            pady=scaled_px(1, self._ui_scale),
            **kwargs,
        )

    def _checkbutton(self, parent, text, variable):
        return tk.Checkbutton(
            parent,
            text=text,
            variable=variable,
            bg=self._CARD,
            fg=self._TEXT,
            activebackground=self._CARD,
            activeforeground=self._TEXT,
            selectcolor=WHITE,
            highlightthickness=0,
            anchor="w",
            font=self._settings_font("default"),
        )

    def _show_settings_section(self, index=None):
        if not isinstance(index, int):
            index = getattr(self, "_active_settings_section", 0)
        if 0 <= index < len(self._settings_pages):
            self._active_settings_section = index
            self._settings_page_hosts[index].tkraise()
            self.after_idle(lambda i=index: self._sync_settings_page(i))
            for nav_index, (item, indicator, button) in enumerate(self._nav_buttons):
                selected = nav_index == index
                bg = self._ACCENT_SOFT if selected else self._SIDEBAR
                item.configure(bg=bg)
                indicator.configure(bg=self._ACCENT if selected else self._SIDEBAR)
                button.configure(
                    bg=bg,
                    fg=self._ACCENT if selected else self._TEXT,
                    relief="sunken" if selected else "raised",
                    font=self._settings_font("bold") if selected else self._settings_font("default"),
                )

    def _nodes_xview_changed(self, first, last):
        try:
            self.nodes_tree_x.set(first, last)
            self._set_node_scrollbar(self.nodes_tree_x, float(first), float(last), "x")
        except (AttributeError, tk.TclError, TypeError, ValueError):
            pass

    def _nodes_yview_changed(self, first, last):
        try:
            self.nodes_tree_y.set(first, last)
            self._set_node_scrollbar(self.nodes_tree_y, float(first), float(last), "y")
        except (AttributeError, tk.TclError, TypeError, ValueError):
            pass

    @staticmethod
    def _scroll_range_overflows(first, last):
        return float(first) > 0.001 or float(last) < 0.999

    def _set_node_scrollbar(self, scrollbar, first, last, axis):
        needs_scroll = self._scroll_range_overflows(first, last)
        if needs_scroll and (not scrollbar.winfo_ismapped()):
            if axis == "x":
                scrollbar.grid(row=1, column=0, sticky="ew")
            else:
                scrollbar.grid(row=0, column=1, sticky="ns")
        elif not needs_scroll and scrollbar.winfo_ismapped():
            scrollbar.grid_remove()

    def _refresh_node_scrollbars(self):
        try:
            x_first, x_last = self.nodes_tree.xview()
            y_first, y_last = self.nodes_tree.yview()
            self._set_node_scrollbar(self.nodes_tree_x, x_first, x_last, "x")
            self._set_node_scrollbar(self.nodes_tree_y, y_first, y_last, "y")
        except (AttributeError, tk.TclError):
            pass

    def _populate_node_tree(self, select_index=None):
        self.nodes_tree.delete(*self.nodes_tree.get_children())
        self._node_item_data.clear()
        selected = None
        for index, rec in enumerate(self._node_records):
            status = "hidden" if rec.get("hidden") else "online" if rec.get("online") else "offline"
            agent = rec.get("agent", True)
            iid = self.nodes_tree.insert(
                "",
                "end",
                values=(
                    rec.get("name", ""),
                    rec.get("ip", ""),
                    rec.get("os", ""),
                    status,
                    rec.get("rdp_user", "") if agent else "-",
                    normalized_rdp_port(rec.get("rdp_port")) if agent else "-",
                    self._credential_status(rec),
                ),
            )
            self._node_item_data[iid] = rec
            if index == select_index:
                selected = iid
        if selected:
            self.nodes_tree.selection_set(selected)
            self.nodes_tree.focus(selected)
            self.nodes_tree.see(selected)
        self._sync_node_buttons()
        self.after_idle(self._refresh_node_scrollbars)

    def _credential_status(self, record):
        if record.get("agent") is False:
            return "-"
        ip = str(record.get("ip") or "").strip()
        if not ip:
            return "None"
        try:
            return "Saved" if rdp_credential_exists(ip) else "None"
        except Exception:
            return "Unknown"

    def _selected_node(self):
        selected = self.nodes_tree.selection()
        if not selected:
            return None
        return self._node_item_data.get(selected[0])

    def _sync_node_buttons(self):
        selected = self._selected_node()
        edit_state = "normal" if selected is not None else "disabled"
        is_target = bool(selected and rdp_targets([selected]))
        credential_state = "normal" if is_target else "disabled"
        self.btn_node_edit.configure(state=edit_state)
        self.btn_credential_delete.configure(state=credential_state)

    def _node_editor(self, record):
        original = record or {}
        win = tk.Toplevel(self)
        editor_title = "Edit node"
        win.title(editor_title)
        win.configure(bg=self._SURFACE)
        win.transient(self)
        win.grab_set()
        win.resizable(False, False)
        shell = tk.Frame(
            win, bg=self._SURFACE, padx=scaled_px(22, self._ui_scale), pady=scaled_px(20, self._ui_scale)
        )
        shell.pack(fill="both", expand=True)
        tk.Label(
            shell,
            text=editor_title,
            bg=self._SURFACE,
            fg=self._TEXT,
            anchor="w",
            font=("Segoe UI", 11, "bold"),
        ).pack(fill="x")
        tk.Label(
            shell,
            text=f"{original.get('ts_name', '')}  ·  {original.get('ip', '')}  ·  {original.get('os', '')}",
            bg=self._SURFACE,
            fg=self._MUTED,
            anchor="w",
            font=("Segoe UI", 9),
        ).pack(fill="x", pady=(scaled_px(3, self._ui_scale), scaled_px(14, self._ui_scale)))
        card_edge = tk.LabelFrame(shell, text=" Node ", bg=self._CARD, fg=self._TEXT, bd=2, relief="groove")
        card_edge.pack(fill="x")
        form = tk.Frame(
            card_edge, bg=self._CARD, padx=scaled_px(12, self._ui_scale), pady=scaled_px(10, self._ui_scale)
        )
        form.pack(fill="both", expand=True)
        form.columnconfigure(1, weight=1)

        def entry(label, value, row):
            tk.Label(form, text=label, bg=self._CARD, fg=self._TEXT, anchor="w", font=("Segoe UI", 9)).grid(
                row=row, column=0, sticky="w", pady=scaled_px(5, self._ui_scale)
            )
            widget = tk.Entry(
                form,
                width=30,
                bg=WHITE,
                fg=self._TEXT,
                relief="sunken",
                bd=1,
                highlightthickness=0,
                font=("Segoe UI", 9),
            )
            widget.insert(0, value or "")
            widget.grid(
                row=row,
                column=1,
                sticky="ew",
                padx=(scaled_px(10, self._ui_scale), 0),
                pady=scaled_px(5, self._ui_scale),
                ipady=scaled_px(4, self._ui_scale),
            )
            return widget

        agent = original.get("agent", True)
        e_name = entry("Name:", original.get("name", ""), 0)
        e_rdp = entry("RDP account:", original.get("rdp_user", ""), 1)
        e_rdp_port = entry("RDP port:", original.get("rdp_port", 3389), 2)
        if not agent:
            e_rdp.configure(state="disabled")
            e_rdp_port.configure(state="disabled")
        hidden = tk.BooleanVar(value=bool(original.get("hidden")))
        tk.Checkbutton(
            form,
            text="Hide this device in RCM",
            variable=hidden,
            bg=self._CARD,
            fg=self._TEXT,
            activebackground=self._CARD,
            selectcolor=WHITE,
            highlightthickness=0,
            anchor="w",
            font=("Segoe UI", 9),
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(scaled_px(4, self._ui_scale), 0))
        tk.Label(
            form,
            text="Example: MY-PC\\user  ·  RDP port defaults to 3389",
            bg=self._CARD,
            fg=self._MUTED,
            font=("Segoe UI", 8),
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(scaled_px(4, self._ui_scale), 0))
        result = {"value": None}

        def accept():
            try:
                rdp_port = (
                    int(e_rdp_port.get().strip()) if agent else normalized_rdp_port(original.get("rdp_port"))
                )
                if not 1 <= rdp_port <= 65535:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Node", "RDP port must be an integer from 1 to 65535.", parent=win)
                return
            updated = dict(original)
            updated.update(
                {
                    "name": e_name.get().strip() or original.get("ts_name", ""),
                    "rdp_user": e_rdp.get().strip() if agent else "",
                    "rdp_port": rdp_port,
                    "hidden": bool(hidden.get()),
                }
            )
            result["value"] = updated
            win.destroy()

        actions = tk.Frame(shell, bg=self._SURFACE)
        actions.pack(fill="x", pady=(scaled_px(14, self._ui_scale), 0))
        self._button(actions, "Save node", accept, primary=True).pack(side="right")
        self._button(actions, "Cancel", win.destroy).pack(
            side="right", padx=(0, scaled_px(8, self._ui_scale))
        )
        win.bind("<Escape>", lambda _e: win.destroy())
        win.bind("<Return>", lambda _e: accept())
        e_name.focus_set()
        self.wait_window(win)
        return result["value"]

    def _edit_selected_node(self):
        record = self._selected_node()
        if record is None:
            return
        index = self._node_records.index(record)
        updated = self._node_editor(record)
        if updated is not None:
            self._node_records[index] = updated
            self._populate_node_tree(index)

    def _credential_action(self, action):
        record = self._selected_node()
        if record is None:
            return
        callback = getattr(self, "_credential_callback", None)
        if callable(callback):
            callback(action, json.loads(json.dumps(record)), self)
            return
        messagebox.showinfo("RDP credentials", "Credentials cannot be managed from this window.", parent=self)

    def _new_pc_guide_text(self) -> str:
        return self._settings_help_text("English")

    def _show_new_pc_guide(self):
        self._show_settings_section(5)
        try:
            self.help_text.yview_moveto(0.0)
            self.cmb_help_language.focus_set()
        except Exception:
            pass

    @staticmethod
    def _help_font(language: str) -> str:
        return {"한국어": "Malgun Gothic", "日本語": "Yu Gothic UI", "中文": "Microsoft YaHei UI"}.get(
            language, "Segoe UI"
        )

    def _refresh_help_text(self):
        language = self.var_help_language.get() or "English"
        content = self._settings_help_text(language)
        self.help_text.configure(state="normal", font=(self._help_font(language), 9))
        self.help_text.delete("1.0", "end")
        self.help_text.insert("1.0", content)
        self.help_text.configure(state="disabled")
        self.help_text.yview_moveto(0.0)

    def _copy_help_text(self):
        language = self.var_help_language.get() or "English"
        self.clipboard_clear()
        self.clipboard_append(self._settings_help_text(language))

    def _settings_help_text(self, language: str) -> str:
        cfg = getattr(self, "cfg", None) or {}
        master = getattr(self, "__dict__", {}).get("master")
        try:
            poll = int(round(float(cfg.get("tailscale_poll_sec") or 30.0)))
        except (TypeError, ValueError):
            poll = 30
        return help_text.render(
            language,
            host=socket.gethostname(),
            local_ip=str(getattr(master, "ip", "") or "") or resolve_local_ip(cfg) or "auto",
            rcm_port=int(cfg.get("temp_port") or 8866),
            poll=poll,
        )

    def _field(self, parent, label, value, row):
        tk.Label(
            parent, text=label, bg=self._CARD, fg=self._TEXT, anchor="w", font=self._settings_font("default")
        ).grid(row=row, column=0, sticky="w", pady=scaled_px(3, self._ui_scale))
        e = tk.Entry(
            parent,
            width=22,
            relief="sunken",
            bd=1,
            bg=WHITE,
            fg=self._TEXT,
            insertbackground=self._TEXT,
            highlightthickness=0,
            font=self._settings_font("default"),
        )
        e.insert(0, str(value))
        e.grid(
            row=row,
            column=1,
            sticky="ew",
            ipady=scaled_px(2, self._ui_scale),
            pady=scaled_px(3, self._ui_scale),
            padx=(scaled_px(7, self._ui_scale), 0),
        )
        return e

    def _optionmenu(self, parent, label, values, current, row):
        tk.Label(
            parent, text=label, bg=self._CARD, fg=self._TEXT, anchor="w", font=self._settings_font("default")
        ).grid(row=row, column=0, sticky="w", pady=scaled_px(3, self._ui_scale))
        var = tk.StringVar(value=current)
        om = tk.OptionMenu(parent, var, *tuple(values))
        om.configure(
            width=18,
            anchor="w",
            bg=self._CARD,
            fg=self._TEXT,
            activebackground=self._ACCENT_SOFT,
            activeforeground=self._TEXT,
            relief="raised",
            bd=2,
            highlightthickness=0,
            font=self._settings_font("default"),
            padx=scaled_px(4, self._ui_scale),
            pady=scaled_px(1, self._ui_scale),
        )
        om["menu"].configure(font=self._settings_font("default"))
        om.grid(
            row=row,
            column=1,
            sticky="ew",
            pady=scaled_px(3, self._ui_scale),
            padx=(scaled_px(7, self._ui_scale), 0),
        )
        return var

    def _firewall_check(self):
        name = "RCM-Tailscale-In-8866"
        port = int(self.cfg.get("temp_port") or 8866)
        own = "'" + sys.executable.replace("'", "''") + "'"
        programs = own if getattr(sys, "frozen", False) else own + ", 'Any'"
        look = f"""if (Get-NetAdapter -Name 'Tailscale*' -EA SilentlyContinue) {{ 'adapter' }}
    $r = Get-NetFirewallRule -Name '{name}' -EA SilentlyContinue
    if ($r) {{
      $p = $r | Get-NetFirewallPortFilter; $a = $r | Get-NetFirewallAddressFilter; $x = $r | Get-NetFirewallApplicationFilter
      if ("$($r.Direction)" -eq 'Inbound' -and "$($x.Program)" -in {programs} -and "$($r.Enabled)" -eq 'True' -and "$($r.Action)" -eq 'Allow' -and "$($p.Protocol)" -eq 'TCP' -and "$($p.LocalPort)" -eq '{port}' -and "$($a.RemoteAddress)" -in '100.64.0.0/10', '100.64.0.0/255.192.0.0') {{ 'good' }} else {{ 'different' }}
    }}"""
        try:
            done = subprocess.run(
                ["powershell", "-NoProfile", "-Command", look],
                capture_output=True,
                text=True,
                timeout=20,
                creationflags=CREATE_NO_WINDOW,
            )
            found = (done.stdout or "").split()
            if done.returncode or (done.stderr or "").strip():
                raise OSError("PowerShell reported an error")
        except Exception as exc:
            messagebox.showerror(
                "Firewall", f"The rule could not be checked ({type(exc).__name__}).", parent=self
            )
            return
        if "good" in found:
            messagebox.showinfo(
                "Firewall",
                f"The rule is in place.\n\n{name}: TCP {port}, Tailscale addresses only",
                parent=self,
            )
            return
        if "adapter" not in found:
            messagebox.showerror(
                "Firewall: Tailscale not found",
                "The rule is only needed with Tailscale.\nStart Tailscale and try again.",
                parent=self,
            )
            return
        state = "exists but does not match RCM" if "different" in found else "is missing"
        if not messagebox.askyesno(
            "Firewall",
            f"The rule {name} {state}.\n\nMake it now? It lets Tailscale addresses reach TCP port {port} on this PC.",
            parent=self,
        ):
            return
        program = f" -Program {own}" if getattr(sys, "frozen", False) else ""
        make = f"""$ErrorActionPreference = 'Stop'
    try {{
      Get-NetFirewallRule -Name '{name}' -EA SilentlyContinue | Remove-NetFirewallRule
      New-NetFirewallRule -Name '{name}' -DisplayName '{name}' -Direction Inbound -Protocol TCP -LocalPort {port}{program} -RemoteAddress '100.64.0.0/10' -Action Allow | Out-Null
      Write-Host 'Done.'
    }} catch {{ Write-Host $_.Exception.Message }}
    Read-Host 'Press Enter to close'"""
        encoded = base64.b64encode(make.encode("utf-16-le")).decode("ascii")
        try:
            if (
                ctypes.windll.shell32.ShellExecuteW(
                    None, "runas", "powershell.exe", f"-NoProfile -EncodedCommand {encoded}", None, 1
                )
                <= 32
            ):
                raise OSError("PowerShell could not be started")
        except Exception as exc:
            messagebox.showerror("Firewall", f"{type(exc).__name__}: {exc}", parent=self)

    def _save(self):
        errors = []

        def as_int(entry, label, default=None, min_value=None, max_value=None):
            raw = entry.get().strip()
            if not raw and default is not None:
                raw = str(default)
            try:
                value = int(raw)
            except ValueError:
                errors.append(f"{label} must be an integer.")
                return int(default or 0)
            if min_value is not None and value < min_value:
                errors.append(f"{label} must be >= {min_value}.")
            if max_value is not None and value > max_value:
                errors.append(f"{label} must be <= {max_value}.")
            return value

        def as_float(entry, label, default=None, min_value=None, max_value=None):
            raw = entry.get().strip()
            if not raw and default is not None:
                raw = str(default)
            try:
                value = float(raw)
            except ValueError:
                errors.append(f"{label} must be a number.")
                return float(default or 0)
            if min_value is not None and value < min_value:
                errors.append(f"{label} must be >= {min_value}.")
            if max_value is not None and value > max_value:
                errors.append(f"{label} must be <= {max_value}.")
            return value

        def check_ip(value, label, allow_auto=False):
            if allow_auto and value == "auto":
                return
            try:
                ipaddress.ip_address(value)
            except ValueError:
                errors.append(f"{label} must be a valid IP address.")

        c = json.loads(json.dumps(self.cfg))
        c["this"] = {"ip": self.e_this_ip.get().strip() or "auto"}
        check_ip(c["this"]["ip"], "This IP", allow_auto=True)
        c["poll_interval"] = as_float(self.e_poll, "Refresh sec", 1.5, 0.5, 3600)
        c["tailscale_poll_sec"] = as_float(self.e_ts_poll, "Device list refresh", 30.0, 5.0, 3600)
        c["tailscale_os_filter"] = [
            part.strip().lower() for part in self.e_ts_os.get().replace(";", ",").split(",") if part.strip()
        ]
        c["on_close"] = "tray"
        c["autostart_login"] = bool(self.var_login.get())
        c["temp_enabled"] = bool(self.var_temp_en.get())
        c["temp_warn_c"] = as_float(self.e_temp_warn, "Temp warn", 80, 0, 140)
        c["temp_critical_c"] = as_float(self.e_temp_crit, "Temp critical", 100, 0, 140)
        if c["temp_warn_c"] >= c["temp_critical_c"]:
            errors.append("Temp warn must be lower than temp critical.")
        c["temp_port"] = as_int(self.e_temp_port, "Temp endpoint port", 8866, 1, 65535)
        c["temp_poll_sec"] = as_float(self.e_temp_poll, "Temp poll sec", 2.0, 0.5, 3600)
        c["metrics_enabled"] = bool(self.var_metrics_en.get())
        c["os_cpu_warn_pct"] = as_float(self.e_os_cpu_warn, "CPU warn", 80, 0, 100)
        c["os_cpu_critical_pct"] = as_float(self.e_os_cpu_crit, "CPU critical", 95, 0, 100)
        if c["os_cpu_warn_pct"] >= c["os_cpu_critical_pct"]:
            errors.append("CPU warn must be lower than CPU critical.")
        c["ram_warn_pct"] = as_float(self.e_ram_warn, "RAM warn", 85, 0, 100)
        c["ram_critical_pct"] = as_float(self.e_ram_crit, "RAM critical", 95, 0, 100)
        if c["ram_warn_pct"] >= c["ram_critical_pct"]:
            errors.append("RAM warn must be lower than RAM critical.")
        cleanup_cfg = c.get("process_cleanup")
        if not isinstance(cleanup_cfg, dict):
            cleanup_cfg = json.loads(json.dumps(DEFAULT_CONFIG["process_cleanup"]))
        cleanup_cfg["sample_sec"] = as_float(self.e_cleanup_sample, "Cleanup scan sample", 8.0, 1.0, 60.0)
        cleanup_cfg["grace_sec"] = as_float(self.e_cleanup_grace, "Cleanup grace period", 3.0, 0.5, 30.0)
        cleanup_cfg.setdefault("result_max_age_sec", 60.0)
        cleanup_cfg.setdefault("ignored_fingerprints", [])
        c["process_cleanup"] = cleanup_cfg
        diag_font = str(self.var_diag_font.get() or "Consolas")
        c["diagnostic_font"] = diag_font if diag_font in DIAG_FONT_CHOICES else "Consolas"
        c["ui_scale_mode"] = (
            self.var_ui_scale_mode.get()
            if self.var_ui_scale_mode.get() in ("stable", "windows")
            else "stable"
        )
        ui_scaling = self.e_ui_scaling.get().strip() or "auto"
        if ui_scaling.lower() != "auto":
            try:
                v = float(ui_scaling)
                if not AUTO_UI_SCALING_FLOOR <= v <= AUTO_UI_SCALING_CEILING:
                    errors.append("Stable scaling must be auto or 1.33-3.00.")
            except ValueError:
                errors.append("Stable scaling must be auto or a number.")
        c["ui_scaling"] = ui_scaling
        seen_names = {}
        for rec in self._node_records:
            if rec.get("hidden"):
                continue
            key = _node_label_key(rec.get("name"))
            if key and key in seen_names and (seen_names[key] != rec.get("ip")):
                errors.append(f"Duplicate node name: {rec.get('name')}")
            seen_names.setdefault(key, rec.get("ip"))
        c["node_overrides"] = overrides_from_records(self._node_records, self.cfg.get("node_overrides"))
        c["controller_ips"] = controller_allowlist(c.get("controller_ips", []))
        if errors:
            msg = " ".join(errors[:3])
            if len(errors) > 3:
                msg += f" (+{len(errors) - 3} more)"
            self._set_settings_error(msg)
            return
        try:
            saved = self.on_save(c)
        except Exception as exc:
            self._set_settings_error(f"Could not save settings: {type(exc).__name__}: {exc}")
            return
        if saved is False:
            self._set_settings_error("Could not save settings. Try again.")
            return
        self.destroy()


class LogViewerDialog(tk.Toplevel):

    def __init__(self, master, path):
        super().__init__(master)
        self.ray_log_path = path
        self.trouble_log_path = TROUBLE_LOG_PATH
        self.cleanup_log_path = PROCESS_CLEANUP_LOG_PATH
        self.path = self.ray_log_path
        self.title("RCM Logs")
        try:
            _ls = clamp_scaling(master.tk.call("tk", "scaling"))
        except Exception:
            _ls = AUTO_UI_SCALING_FLOOR
        _lw = scaled_px(760, _ls)
        _lh = scaled_px(460, _ls)
        try:
            _lw = min(_lw, self.winfo_screenwidth() - 40)
            _lh = min(_lh, self.winfo_screenheight() - 80)
        except Exception:
            pass
        self.geometry(f"{_lw}x{_lh}")
        self.minsize(min(scaled_px(560, _ls), _lw), min(scaled_px(320, _ls), _lh))
        self.configure(bg=GRAY)
        self.transient(master)
        try:
            self.iconbitmap(resource_path("assets/icon.ico"))
        except Exception:
            pass
        self.warning_lbl = tk.Label(
            self, text="", bg="#fff4ce", fg="#7a3e00", anchor="w", justify="left", padx=8, pady=4
        )
        self.log_body = tk.Frame(self, bg=GRAY, bd=2, relief="sunken")
        self.log_body.pack(fill="both", expand=True, padx=8, pady=(8, 4))
        self.txt = tk.Text(
            self.log_body,
            wrap="none",
            bg=WHITE,
            fg=BLACK,
            font=("Consolas", 9),
            relief="flat",
            bd=0,
            padx=4,
            pady=4,
        )
        ysb = tk.Scrollbar(self.log_body, orient="vertical", command=self.txt.yview)
        xsb = tk.Scrollbar(self.log_body, orient="horizontal", command=self.txt.xview)
        self.txt.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
        ysb.pack(side="right", fill="y")
        xsb.pack(side="bottom", fill="x")
        self.txt.pack(side="left", fill="both", expand=True)
        bar = tk.Frame(self, bg=GRAY)
        bar.pack(fill="x", padx=8, pady=(0, 8))
        self.btn_ray_log = tk.Button(bar, text="RCM Log", width=9, command=self.show_ray_log)
        self.btn_ray_log.pack(side="left")
        self.btn_trouble_log = tk.Button(bar, text="Trouble", width=9, command=self.show_trouble_log)
        self.btn_trouble_log.pack(side="left", padx=(4, 0))
        self.btn_cleanup_log = tk.Button(bar, text="Cleanup", width=9, command=self.show_cleanup_log)
        self.btn_cleanup_log.pack(side="left", padx=(4, 0))
        self.status_lbl = tk.Label(bar, text="", bg=GRAY, fg=GRAY_DKR, anchor="w", width=1)
        self.status_lbl.pack(side="left", fill="x", expand=True, padx=(8, 0))
        tk.Button(bar, text="Refresh", width=9, command=self.reload).pack(side="right", padx=(4, 0))
        tk.Button(bar, text="Copy", width=8, command=self.copy_all).pack(side="right", padx=(4, 0))
        tk.Button(bar, text="Copy Diag", width=9, command=self.copy_diagnostics).pack(
            side="right", padx=(4, 0)
        )
        tk.Button(bar, text="Close", width=8, command=self.destroy).pack(side="right", padx=(4, 0))
        self.reload()

    def _update_mode_buttons(self):
        try:
            self.btn_ray_log.configure(relief="sunken" if self.path == self.ray_log_path else "raised")
            self.btn_trouble_log.configure(
                relief="sunken" if self.path == self.trouble_log_path else "raised"
            )
            self.btn_cleanup_log.configure(
                relief="sunken" if self.path == self.cleanup_log_path else "raised"
            )
        except tk.TclError:
            pass

    def show_ray_log(self):
        self.path = self.ray_log_path
        self.reload()

    def show_trouble_log(self):
        self.path = self.trouble_log_path
        self.reload()

    def show_cleanup_log(self):
        self.path = self.cleanup_log_path
        self.reload()

    def _set_text(self, text):
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", text)
        self.txt.configure(state="disabled")
        self.txt.see("end")

    def reload(self):
        self._update_mode_buttons()
        try:
            display_path, warning = _newer_legacy_log(self.path)
            if warning:
                self.warning_lbl.configure(text=warning)
                if not self.warning_lbl.winfo_manager():
                    self.warning_lbl.pack(fill="x", padx=8, pady=(8, 0), before=self.log_body)
            elif self.warning_lbl.winfo_manager():
                self.warning_lbl.pack_forget()
            if not os.path.exists(display_path):
                if self.path == self.trouble_log_path:
                    self._set_text(
                        "No trouble events recorded yet.\n\nWARN/ERR diagnostic states will appear here with ports, process counts, cluster view, node snapshots, and the recent ray_monitor.log tail."
                    )
                elif self.path == self.cleanup_log_path:
                    self._set_text(
                        "No process cleanup activity recorded yet.\n\nScans and confirmed termination summaries will appear here. Commands and secrets are never logged."
                    )
                else:
                    self._set_text(f"Log file not found:\n{self.path}")
                self.status_lbl.configure(text="missing")
                return
            size = os.path.getsize(display_path)
            with open(display_path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
            self._set_text(text)
            suffix = "  [legacy recovery]" if warning else ""
            self.status_lbl.configure(text=f"{display_path}  ({size} bytes){suffix}")
        except Exception as exc:
            self._set_text(f"Could not read log:\n{self.path}\n\n{exc}")
            self.status_lbl.configure(text="read error")

    def copy_all(self):
        try:
            text = self.txt.get("1.0", "end-1c")
            self.clipboard_clear()
            self.clipboard_append(text)
            self.status_lbl.configure(text="copied log text")
        except Exception as exc:
            self.status_lbl.configure(text=f"copy failed: {exc}")

    def copy_diagnostics(self):
        try:
            maker = getattr(self.master, "diagnostic_snapshot_text", None)
            if callable(maker):
                text = maker()
            else:
                text = self.txt.get("1.0", "end-1c")
            self.clipboard_clear()
            self.clipboard_append(text)
            self.status_lbl.configure(text="copied diagnostic snapshot")
        except Exception as exc:
            self.status_lbl.configure(text=f"copy diag failed: {exc}")


class RayApp(tk.Tk):

    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self._ui_scaling_target = None
        self._ui_scaling_guard_job = None
        self._duplicate_guard_job = None
        self._duplicate_guard_running = False
        self._apply_ui_scaling_from_config(initial=True)
        self.ip = resolve_local_ip(self.cfg)
        self.cpus = logical_cpus()
        self.inventory: Optional[tailscale_nodes.TailscaleInventory] = None
        self.monitor: Optional[FleetMonitor] = None
        self.apps_monitor: Optional[setup_apps.AppsMonitor] = None
        self.task_runner: Optional[remote_tasks.TaskRunner] = None
        self.alert_engine = alerts.AlertEngine(thresholds=lambda: self.cfg)
        self._tray_fleet_text = ""
        self._main_tab = "nodes"
        self._setup_busy = False
        self._setup_poll_job = None
        self._setup_initial_requested = False
        self._setup_watch_jobs = {}
        self.tray = None
        self._last_view: Optional[FleetView] = None
        self._rdp_probe_generation = 0
        self._rdp_probe_running = False
        self._closing = False
        self._mon_gen = 0
        self._settings_win: Optional[SettingsDialog] = None
        self._logs_win: Optional[LogViewerDialog] = None
        self._cleanup_win = None
        self._rdp_desktop_namer = None
        self._ui_q: "queue.Queue[Callable]" = queue.Queue()
        self._displayed_nodes: list[NodeView] = []
        self._node_cols: dict = {}
        self._diag_raw = ("STOP", "DIAG WAIT starting monitor...", "NEXT Please wait.")
        self._diag_log_line = "LOG WAIT starting monitor; reading ray_monitor.log"
        self._diag_font = None
        self._diag_ticker_offset = 0
        self._diag_ticker_key = None
        self._diag_tick_job = None
        self._board_feed = (
            BoardFeed(seed=f"{APP_VERSION}-{APP_BUILD_TAG}-{socket.gethostname()}")
            if _HAS_STATUS_BOARD_CONTENT and BoardFeed is not None
            else None
        )
        self._board_line = ""
        self._board_line_ts = 0.0
        self._radio_segments: list[str] = []
        self._radio_recent_heads: list[str] = []
        self._radio_scroll_px = 0
        self._radio_separator = "     |     "
        self._radio_notice_last = ""
        self._radio_notice_ts = 0.0
        self._radio_notice_cooldown_sec = 60.0
        self._last_trouble_key = None
        self._last_trouble_ts = 0.0
        self._diag_probe_ts = 0.0
        self._diag_probe = (False, 0)
        self._layout_fit_done = False
        self._last_fit_geometry = None
        self._last_screen_size = None
        self._last_monitor_dpi = None
        self._last_display_signature = None
        self._init_ui_fonts()
        self.option_add("*Font", "RCMDefaultFont")
        self.option_add("*Background", GRAY)
        self.option_add("*Foreground", BLACK)
        self.option_add("*highlightThickness", 0)
        self.title(f"Ray Cluster Manager {APP_VERSION} [{APP_BUILD_TAG}]")
        w, h, min_w, min_h, self._layout_mode = self._choose_main_geometry()
        self._main_width = w
        self._base_main_width = w
        self._main_min_width = min_w
        self._main_min_height = min_h
        try:
            saved_w = int(self.cfg.get("main_width") or 0)
        except (TypeError, ValueError):
            saved_w = 0
        if saved_w > 0:
            self._main_width = saved_w
        self.geometry(f"{w}x{h}")
        self.minsize(min_w, min_h)
        self.maxsize(max(min_w, self.winfo_screenwidth() - 40), max(min_h, self.winfo_screenheight() - 60))
        self.resizable(True, True)
        self.configure(bg=GRAY)
        try:
            self.iconbitmap(resource_path("assets/icon.ico"))
        except Exception:
            pass
        self._build_ui()
        self._apply_diag_font()
        w, h, min_w, min_h = self._fit_main_geometry(force=True)
        self.after(160, self._auto_fit_startup)
        self.protocol("WM_DELETE_WINDOW", self._on_close_button)
        self.apply_login_autostart(self.cfg.get("autostart_login", False))
        self._log("node list: Tailscale (tailscale status --json)")
        self._log(
            f"layout: {self._layout_mode} geometry={w}x{h} min={min_w}x{min_h} screen={self.winfo_screenwidth()}x{self.winfo_screenheight()}"
        )
        self.after(25, self._drain_ui_q)
        self._start_ui_watchdog()
        self._start_inventory()
        self._start_monitor()
        if _HAS_TRAY:
            self._build_tray()
        self._temp_srv = None
        self._metrics_retry_job = None
        self._startup_binary_sha = file_sha256(current_binary_path())
        self._log(f"v{APP_VERSION} build {APP_BUILD_DATE}  PID={os.getpid()}")
        startup_dup = os.environ.pop("RCM_STARTUP_DUP_CLEANUP", "")
        if startup_dup:
            self._log("duplicate guard startup: " + startup_dup)
        self._log(f"binary: {current_binary_path()}")
        self._log(f"binary sha256: {self._startup_binary_sha}")
        try:
            self._log(
                f"dpi: {_DPI_AWARENESS} tk_scaling={self.tk.call('tk', 'scaling')} fpixels_1i={self.winfo_fpixels('1i')} screen={self.winfo_screenwidth()}x{self.winfo_screenheight()}"
            )
        except Exception:
            self._log(f"dpi: {_DPI_AWARENESS}")
        self._log(
            f"ui scale: mode={self.cfg.get('ui_scale_mode', 'stable')} setting={self.cfg.get('ui_scaling', 'auto')} target={self._ui_scaling_target or 'windows'} actual={self._current_tk_scaling()}"
        )
        self._schedule_ui_scaling_guard()
        self._schedule_duplicate_guard()
        if _HAS_TEMPS_SERVER:
            self._log("metrics server module: OK (temps_server imported)")
        else:
            self._log(f"metrics server module: UNAVAILABLE - {_temps_server_import_error}")
        if _HAS_SENSOR:
            self._log("sensor_poller module: OK")
            if self.cfg.get("temp_enabled", True):
                try:
                    err = sensor_poller.get_poller().open()
                    if err:
                        self._log(f"sensor_poller.open() FAILED: {err}")
                    else:
                        test = sensor_poller.get_poller().read()
                        self._log(
                            f"sensor_poller test read: pkg={test.cpu_pkg} max={test.cpu_max} err={test.error or 'none'}"
                        )
                except Exception as exc:
                    self._log(f"sensor_poller open exception: {type(exc).__name__}: {exc}")
            else:
                self._log("sensor_poller: skipped (temperature monitoring disabled)")
        else:
            self._log(f"sensor_poller: UNAVAILABLE - {_sensor_import_error}")
        self._temp_srv_port = None
        self._temp_polling = False
        self._start_apps_monitor()
        self._start_task_runner()
        self._start_alert_toasts()
        self._sync_metrics_runtime()
        self._start_agent_watch()
        if os.environ.get("RCM_NON_ADMIN") == "1":
            self._log("WARNING: non-admin mode: CPU temperatures and power unavailable")
            try:
                self.admin_lbl.configure(
                    text="⚠ Not running as administrator: CPU temperatures and power are unavailable. Quit, then right-click and run as administrator."
                )
                self.admin_lbl.pack_forget()
                self.admin_lbl.pack(fill="x", side="top", before=self._head_frame)
            except Exception:
                pass
        test_quit_after = os.environ.get("RCM_TEST_QUIT_AFTER_MS")
        if test_quit_after and _skip_uac_for_tests():
            try:
                delay_ms = max(500, int(float(test_quit_after)))
                self.after(delay_ms, lambda: self._quit(source="test-auto"))
                self._log(f"test auto quit scheduled in {delay_ms}ms")
            except Exception as exc:
                self._log(f"test auto quit ignored: {exc}")

    def _choose_main_geometry(self):
        return (1120, 470, 620, 430, "quitguard")

    def _min_content_width(self) -> int:
        width = 0
        try:
            btnrow = getattr(self, "btnrow", None)
            if btnrow is not None:
                width = int(btnrow.winfo_reqwidth()) + 2 * int(getattr(self, "_btnrow_outer_pad_x", 0))
            head = getattr(self, "_head_frame", None)
            if head is not None:
                width = max(width, int(head.winfo_reqwidth()) + 16)
            nodes = getattr(self, "_nodes_group", None)
            if nodes is not None:
                width = max(width, int(nodes.winfo_reqwidth()) + 16)
        except tk.TclError:
            pass
        return width

    def _fit_main_geometry(self, force=False):
        preferred_w = int(getattr(self, "_main_width", 880) or 880)
        min_w = int(getattr(self, "_main_min_width", 520) or 520)
        min_h = int(getattr(self, "_main_min_height", 340) or 340)
        if getattr(self, "_main_tab", "nodes") != "nodes":
            self._fit_pending_for_nodes = True
            return (int(self.winfo_width()), int(self.winfo_height()), min_w, min_h)
        try:
            self.update_idletasks()
            min_w = max(min_w, self._min_content_width())
            screen_w = int(self.winfo_screenwidth())
            screen_max_w = max(min_w, screen_w - 40)
            cur_w = int(self.winfo_width())
            desired_w = max(min_w, min(preferred_w, screen_max_w))
            if force:
                width = desired_w
            else:
                width = cur_w if cur_w >= min_w else desired_w
                width = max(min_w, min(width, screen_max_w))
            req_h = int(self.winfo_reqheight())
            screen_h = int(self.winfo_screenheight())
            max_h = max(min_h, screen_h - 80)
            height = max(min_h, min(req_h + 4, max_h))
            min_h = min(height, max(min_h, req_h))
            target = (width, height)
            if force or target != self._last_fit_geometry:
                cur = (int(self.winfo_width()), int(self.winfo_height()))
                if force or cur != target:
                    self.geometry(f"{width}x{height}")
                self.minsize(min_w, min_h)
                self.maxsize(screen_max_w, max(height, int(self.winfo_screenheight()) - 60))
                self.resizable(True, True)
                self._last_fit_geometry = target
            self._last_screen_size = (screen_w, screen_h)
            return (width, height, min_w, min_h)
        except Exception:
            self.geometry(f"{preferred_w}x430")
            self.minsize(min_w, min_h)
            screen_w = int(self.winfo_screenwidth())
            screen_h = int(self.winfo_screenheight())
            self.maxsize(max(min_w, screen_w - 40), max(min_h, screen_h - 60))
            self.resizable(True, True)
            self._last_screen_size = (screen_w, screen_h)
            return (preferred_w, 430, min_w, min_h)

    def _monitor_dpi_for_window(self):
        if not _IS_WIN:
            return None
        try:
            user32 = ctypes.windll.user32
            hwnd = ctypes.c_void_p(int(self.winfo_id()))
            try:
                user32.GetAncestor.restype = ctypes.c_void_p
                user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
                top = user32.GetAncestor(hwnd, 2)
                if top:
                    hwnd = ctypes.c_void_p(top)
            except Exception:
                pass
            try:
                user32.GetDpiForWindow.restype = ctypes.c_uint
                user32.GetDpiForWindow.argtypes = [ctypes.c_void_p]
                dpi = int(user32.GetDpiForWindow(hwnd))
                if dpi > 0:
                    return float(dpi)
            except Exception:
                pass
            try:
                user32.MonitorFromWindow.restype = ctypes.c_void_p
                user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
                hmon = user32.MonitorFromWindow(hwnd, 2)
                dx = ctypes.c_uint(0)
                dy = ctypes.c_uint(0)
                shcore = ctypes.windll.shcore
                shcore.GetDpiForMonitor.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_int,
                    ctypes.POINTER(ctypes.c_uint),
                    ctypes.POINTER(ctypes.c_uint),
                ]
                if (
                    shcore.GetDpiForMonitor(ctypes.c_void_p(hmon), 0, ctypes.byref(dx), ctypes.byref(dy)) == 0
                    and dx.value > 0
                ):
                    return float(dx.value)
            except Exception:
                pass
        except Exception:
            return None
        return None

    def _comfort_floor_scaling(self, screen_w=None):
        if screen_w is None:
            screen_w = self._monitor_width_for_window() or self._safe_screen_w()
        return comfort_floor_for_screen(screen_w)

    def _current_tk_scaling(self):
        try:
            return float(self.tk.call("tk", "scaling"))
        except Exception:
            return None

    def _clamped_ui_scaling(self, value):
        return clamp_scaling(value)

    def _configured_ui_scaling_target(self, current=None, live=False):
        mode = str(self.cfg.get("ui_scale_mode") or "stable").lower()
        if mode == "windows":
            return None
        if current is None:
            current = self._current_tk_scaling()
        raw = str(self.cfg.get("ui_scaling", "auto")).strip().lower()
        if raw in ("", "auto"):
            if live:
                dpi = self._monitor_dpi_for_window()
                mon_w = self._monitor_width_for_window() or self._safe_screen_w()
                return fit_scale(dpi, mon_w)
            return self._clamped_ui_scaling(current)
        return self._clamped_ui_scaling(raw)

    def _apply_ui_scaling_from_config(self, initial=False):
        current = self._current_tk_scaling()
        target = self._configured_ui_scaling_target(current, live=not initial)
        self._ui_scaling_target = target
        if current is None:
            return target
        if target is None:
            if not initial:
                self._refresh_ui_fonts()
            return target
        try:
            if abs(float(current) - float(target)) > 0.01:
                self.tk.call("tk", "scaling", float(target))
            if not initial:
                self._refresh_ui_fonts()
        except Exception:
            pass
        return target

    def _schedule_ui_scaling_guard(self):
        if self._closing:
            return
        try:
            self._guard_ui_scaling()
        except Exception:
            pass

    def _guard_ui_scaling(self):
        if self._closing:
            return
        try:
            mode = str(self.cfg.get("ui_scale_mode") or "stable").lower()
            raw = str(self.cfg.get("ui_scaling", "auto")).strip().lower()
            auto = mode != "windows" and raw in ("", "auto")
            dpi = self._monitor_dpi_for_window()
            mon_w = self._monitor_width_for_window() or self._safe_screen_w()
            work = self._monitor_work_area_for_window()
            signature = (round(float(dpi), 1) if dpi else None, int(mon_w), tuple((int(v) for v in work)))
            previous = getattr(self, "_last_display_signature", None)
            display_changed = previous is not None and signature != previous
            self._last_display_signature = signature
            self._last_monitor_dpi = dpi
            current = self._current_tk_scaling()
            target = self._configured_ui_scaling_target(current, live=True)
            scale_drift = (
                target is not None and current is not None and (abs(float(current) - float(target)) > 0.02)
            )
            if auto and (display_changed or scale_drift):
                self._log(f"display: auto resync signature={previous}->{signature} scale={current}->{target}")
                self._fit_to_monitor(persist=False, reason="display-change")
                self.update_idletasks()
                self._fit_to_content(persist=False)
            elif mode == "windows" and display_changed:
                self._refresh_ui_fonts()
                self.update_idletasks()
                self._fit_to_content(persist=False)
            elif target is not None and scale_drift:
                self.tk.call("tk", "scaling", float(target))
                self._refresh_ui_fonts()
                self._log(f"ui scale: restored explicit setting {current:.3f}->{target:.3f}")
                self.update_idletasks()
                self._fit_to_content(persist=False)
        finally:
            if not self._closing:
                self._ui_scaling_guard_job = self.after(2500, self._guard_ui_scaling)

    def _safe_screen_w(self):
        try:
            return int(self.winfo_screenwidth())
        except Exception:
            return 1920

    def _monitor_width_for_window(self):
        if not _IS_WIN:
            return None
        try:
            user32 = ctypes.windll.user32
            hwnd = ctypes.c_void_p(int(self.winfo_id()))
            try:
                user32.GetAncestor.restype = ctypes.c_void_p
                user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
                top = user32.GetAncestor(hwnd, 2)
                if top:
                    hwnd = ctypes.c_void_p(top)
            except Exception:
                pass
            user32.MonitorFromWindow.restype = ctypes.c_void_p
            user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            hmon = user32.MonitorFromWindow(hwnd, 2)
            if not hmon:
                return None

            class _RECT(ctypes.Structure):
                _fields_ = [
                    ("left", ctypes.c_long),
                    ("top", ctypes.c_long),
                    ("right", ctypes.c_long),
                    ("bottom", ctypes.c_long),
                ]

            class _MONITORINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", ctypes.c_ulong),
                    ("rcMonitor", _RECT),
                    ("rcWork", _RECT),
                    ("dwFlags", ctypes.c_ulong),
                ]

            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
            if user32.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(mi)):
                w = int(mi.rcMonitor.right - mi.rcMonitor.left)
                if w > 0:
                    return w
        except Exception:
            return None
        return None

    def _monitor_work_area_for_window(self):
        if _IS_WIN:
            try:
                user32 = ctypes.windll.user32
                hwnd = ctypes.c_void_p(int(self.winfo_id()))
                user32.MonitorFromWindow.restype = ctypes.c_void_p
                user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
                hmon = user32.MonitorFromWindow(hwnd, 2)

                class _RECT(ctypes.Structure):
                    _fields_ = [
                        ("left", ctypes.c_long),
                        ("top", ctypes.c_long),
                        ("right", ctypes.c_long),
                        ("bottom", ctypes.c_long),
                    ]

                class _MONITORINFO(ctypes.Structure):
                    _fields_ = [
                        ("cbSize", ctypes.c_ulong),
                        ("rcMonitor", _RECT),
                        ("rcWork", _RECT),
                        ("dwFlags", ctypes.c_ulong),
                    ]

                mi = _MONITORINFO()
                mi.cbSize = ctypes.sizeof(_MONITORINFO)
                if user32.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(mi)):
                    rc = mi.rcWork
                    return (
                        int(rc.left),
                        int(rc.top),
                        max(1, int(rc.right - rc.left)),
                        max(1, int(rc.bottom - rc.top)),
                    )
            except Exception:
                pass
        return (0, 0, max(1, int(self.winfo_screenwidth())), max(1, int(self.winfo_screenheight())))

    def _set_node_scrollbars(self, horizontal=False, vertical=False):
        for widget in (self.nodes_hscroll, self.nodes_vscroll):
            try:
                widget.pack_forget()
            except Exception:
                pass
        if vertical:
            self.nodes_vscroll.pack(side="right", fill="y", before=self.nodes_list)
        if horizontal:
            self.nodes_hscroll.pack(side="bottom", fill="x", before=self.nodes_list)

    def _fit_to_content(self, persist=True):
        if getattr(self, "_main_tab", "nodes") != "nodes":
            self._fit_pending_for_nodes = True
            return None
        try:
            self._set_node_scrollbars(horizontal=False, vertical=False)
            self.update_idletasks()
            header_text = str(self.nodes_header.cget("text") or "").rstrip()
            rows = [str(v).rstrip() for v in self.nodes_list.get(0, "end")]
            header_font = tkfont.Font(root=self, font=self.nodes_header.cget("font"))
            row_font = tkfont.Font(root=self, font=self.nodes_list.cget("font"))
            text_width = header_font.measure(header_text)
            if rows:
                text_width = max(text_width, max((row_font.measure(v) for v in rows)))
            char_width = max(1, header_font.measure("0"), row_font.measure("0"))
            row_height = max(1, int(row_font.metrics("linespace")) + 2)
            current_w = max(1, int(self.winfo_width()))
            current_h = max(1, int(self.winfo_height()))
            viewport_w = max(1, int(self.nodes_list.winfo_width()))
            viewport_h = max(1, int(self.nodes_list.winfo_height()))
            chrome_w = max(0, current_w - viewport_w)
            chrome_h = max(0, current_h - viewport_h)
            chrome_h = max(chrome_h, int(self.winfo_reqheight()) - int(self.nodes_list.winfo_reqheight()))
            vbar_w = max(0, int(self.nodes_vscroll.winfo_reqwidth()))
            hbar_h = max(0, int(self.nodes_hscroll.winfo_reqheight()))
            work = self._monitor_work_area_for_window()
            action_row_min_w = max(int(self._main_min_width), self._min_content_width())
            fit_min_w = min(action_row_min_w, max(1, int(work[2])))
            content_min_h = chrome_h + (len(rows) + 1) * row_height
            fit_min_h = min(int(self._main_min_height), int(content_min_h))
            layout = content_fit_geometry(
                text_width,
                char_width,
                len(rows),
                row_height,
                chrome_w,
                chrome_h,
                work,
                current_xy=(self.winfo_x(), self.winfo_y()),
                min_size=(fit_min_w, fit_min_h),
                right_margin_chars=2,
                spare_rows=1,
                vertical_scrollbar_width_px=vbar_w,
                horizontal_scrollbar_height_px=hbar_h,
            )
            self.nodes_list.configure(height=max(1, layout["visible_rows"]))
            self._set_node_scrollbars(
                horizontal=layout["horizontal_scroll"], vertical=layout["vertical_scroll"]
            )
            self.geometry(f"{layout['width']}x{layout['height']}+{layout['x']}+{layout['y']}")
            self.minsize(fit_min_w, int(layout["height"]))
            self.maxsize(work[2], work[3])
            self._main_width = int(layout["width"])
            self._last_fit_geometry = (layout["width"], layout["height"])
            self._layout_fit_done = True
            if persist:
                self.cfg["main_width"] = int(layout["width"])
                save_config(self.cfg)
            self._log(
                f"fit-to-content: rows={len(rows)}+1 text={text_width}px char={char_width}px min_w={fit_min_w}px geometry={layout['width']}x{layout['height']} scroll={layout['horizontal_scroll']}/{layout['vertical_scroll']}"
            )
            return layout
        except Exception as exc:
            self._log(f"fit-to-content failed: {type(exc).__name__}: {exc}")
            return None

    def _fit_to_monitor(self, persist=False, reason="manual", apply_geometry=True):
        try:
            self.update_idletasks()
            before = self._current_tk_scaling()
            dpi = self._monitor_dpi_for_window()
            mon_w = self._monitor_width_for_window() or self._safe_screen_w()
            mode = str(self.cfg.get("ui_scale_mode") or "stable").lower()
            raw = str(self.cfg.get("ui_scaling", "auto")).strip().lower()
            if mode == "windows":
                target = self._current_tk_scaling() or AUTO_UI_SCALING_FLOOR
                apply_scale = False
            elif raw in ("", "auto"):
                target = fit_scale(dpi, mon_w)
                apply_scale = True
            else:
                target = clamp_scaling(raw)
                apply_scale = True
            target = round(float(target), 3)
            self._ui_scaling_target = target
            self._last_monitor_dpi = dpi
            base_w = int(getattr(self, "_base_main_width", None) or MAIN_BASE_WIDTH)
            self._main_width = fit_width(target, mon_w, base_w=base_w, min_w=self._main_min_width)
            if apply_scale:
                try:
                    self.tk.call("tk", "scaling", float(target))
                except Exception:
                    pass
            self._refresh_ui_fonts()
            if persist:
                self.cfg["main_width"] = int(self._main_width)
                try:
                    save_config(self.cfg)
                except Exception:
                    pass
            self._layout_fit_done = False
            if apply_geometry:
                self._fit_main_geometry(force=True)
            after = self._current_tk_scaling()
            try:
                work = self._monitor_work_area_for_window()
                self._last_display_signature = (
                    round(float(dpi), 1) if dpi else None,
                    int(mon_w),
                    tuple((int(v) for v in work)),
                )
            except Exception:
                pass
            try:
                self._last_screen_size = (int(self.winfo_screenwidth()), int(self.winfo_screenheight()))
            except Exception:
                pass
            self._log(
                f"fit-to-monitor ({reason}): dpi={dpi} mon_w={mon_w} target={target} scale {before}->{after} width->{self._main_width} mode={mode}/{raw} persist={persist}"
            )
            return target
        except Exception as exc:
            self._log(f"fit-to-monitor failed ({reason}): {type(exc).__name__}: {exc}")
            return None

    def _do_fit_monitor(self):
        self._show_main_tab("nodes")
        self._fit_to_monitor(persist=False, reason="button", apply_geometry=False)
        self.update_idletasks()
        self._fit_to_content(persist=True)

    def _auto_fit_monitor(self, reason="startup"):
        if getattr(self, "_closing", False):
            return
        self._fit_to_monitor(persist=False, reason=reason)

    def _auto_fit_startup(self):
        if getattr(self, "_closing", False):
            return
        self._auto_fit_monitor(reason="startup")
        self.after(500, self._auto_fit_startup_content)

    def _auto_fit_startup_content(self):
        if getattr(self, "_closing", False):
            return
        self._fit_to_content(persist=True)

    def _schedule_duplicate_guard(self):
        if self._closing or not _IS_WIN:
            return
        if _test_disable_duplicate_guard():
            return
        if getattr(self, "_duplicate_guard_job", None) is not None:
            return
        try:
            self._duplicate_guard_job = self.after(12000, self._duplicate_guard_tick)
        except tk.TclError:
            self._duplicate_guard_job = None

    def _duplicate_guard_tick(self):
        self._duplicate_guard_job = None
        if self._closing or not _IS_WIN:
            return
        if self._duplicate_guard_running:
            self._schedule_duplicate_guard()
            return
        self._duplicate_guard_running = True

        def work():
            ok = True
            msg = ""
            try:
                ok, msg = _cleanup_duplicate_rcm_processes(
                    self._log, should_continue=lambda: not self._closing
                )
            except Exception as exc:
                ok = False
                msg = f"duplicate guard failed: {type(exc).__name__}: {exc}"

            def apply():
                self._duplicate_guard_running = False
                if self._closing:
                    return
                if msg and msg != "no duplicate RCM processes":
                    self._queue_radio_notice("DUPLICATE RCM :: " + msg)
                if not ok:
                    self._set_diag(
                        "WARN",
                        "DIAG WARN multiple RCM processes",
                        "NEXT Run current RCM as admin or close old RCM in Task Manager.",
                        display_line1="LOG WARN " + msg,
                    )
                self._schedule_duplicate_guard()

            self._post(apply)

        threading.Thread(target=work, daemon=True, name="DuplicateRcmGuard").start()

    def _record_guard_trouble(self, message: str):
        try:
            _append_log_record(
                TROUBLE_LOG_PATH, time.strftime("%Y-%m-%d %H:%M:%S ") + f"[WARN] {message}\n\n"
            )
        except Exception:
            pass

    def _sync_metrics_runtime(self):
        if not _HAS_TEMPS_SERVER:
            self._log(f"metrics server unavailable: {_temps_server_import_error}")
            return
        if getattr(self, "_metrics_retry_job", None) is not None:
            try:
                self.after_cancel(self._metrics_retry_job)
            except Exception:
                pass
            self._metrics_retry_job = None
        temp_on = bool(self.cfg.get("temp_enabled", True))
        want_server = True
        port = int(self.cfg.get("temp_port", 8866))
        poll_sec = max(0.5, float(self.cfg.get("temp_poll_sec", 2.0)))
        if temp_on and _HAS_SENSOR:
            if not getattr(self, "_temp_polling", False) or getattr(self, "_temp_poll_sec", None) != poll_sec:
                try:
                    if getattr(self, "_temp_polling", False):
                        sensor_poller.stop_background_poll()
                    sensor_poller.start_background_poll(interval_sec=poll_sec)
                    self._temp_polling = True
                    self._temp_poll_sec = poll_sec
                    self._log(f"sensor_poller: running ({poll_sec}s)")
                except Exception as exc:
                    self._log(f"sensor_poller start error: {exc}")
        elif temp_on and (not _HAS_SENSOR):
            if getattr(self, "_temp_polling", False):
                self._temp_polling = False
                self._temp_poll_sec = None
            self._log(f"sensor_poller unavailable: {_sensor_import_error}")
        elif getattr(self, "_temp_polling", False):
            try:
                if _HAS_SENSOR:
                    sensor_poller.stop_background_poll()
            except Exception as exc:
                self._log(f"sensor_poller stop error: {exc}")
            self._temp_polling = False
            self._temp_poll_sec = None
            self._log("sensor_poller: stopped (temperature monitoring disabled)")
        current_port = getattr(self, "_temp_srv_port", None)
        if self._temp_srv and (not want_server or current_port != port):
            try:
                self._temp_srv.stop()
            except Exception as exc:
                self._log(f"metrics server stop error: {exc}")
            self._temp_srv = None
            self._temp_srv_port = None
        if want_server and self._temp_srv is None:
            try:
                allowed_control_hosts = {str(ip or "").strip() for ip in self.cfg.get("controller_ips", [])}
                self._temp_srv = temps_server.TempsServer(
                    port=port,
                    health_provider=self._health_snapshot,
                    control_allowed_hosts={ip for ip in allowed_control_hosts if ip},
                    fleet_nodes_provider=lambda: fleet_node_records(self.cfg),
                    apps_monitor=self.apps_monitor,
                    task_runner=self.task_runner,
                    alert_monitor=self.alert_engine,
                )
                self._temp_srv.start()
                self._temp_srv_port = port
                if self._temp_srv.wait_ready(timeout=2.0):
                    self._log(f"metrics server: http://0.0.0.0:{port}/metrics")
                    self._note_agent_restarted()
                else:
                    self._log(f"metrics server FAILED: {self._temp_srv.error}")
                    try:
                        self._temp_srv.stop()
                        self._temp_srv.join(timeout=1.0)
                    except Exception:
                        pass
                    self._temp_srv = None
                    self._temp_srv_port = None
                    if not self._closing:
                        self._metrics_retry_job = self.after(15000, self._sync_metrics_runtime)
            except Exception as exc:
                self._temp_srv = None
                self._temp_srv_port = None
                self._log(f"metrics server init error: {exc}")
                if not self._closing:
                    self._metrics_retry_job = self.after(15000, self._sync_metrics_runtime)
        elif not want_server:
            self._log("metrics server: stopped (metrics and temperature disabled)")

    def _start_inventory(self):
        if self.inventory is not None:
            self.inventory.stop()
        cached = [n for n in self.cfg.get("tailscale_cache") or [] if isinstance(n, dict)]
        os_filter = self.cfg.get("tailscale_os_filter")
        if os_filter is None:
            os_filter = tailscale_nodes.DEFAULT_OS_FILTER
        holder = {}

        def on_change(nodes, error):
            self._post(lambda: self._on_tailnet(nodes, error, holder.get("inv")))

        inventory = tailscale_nodes.TailscaleInventory(
            on_change,
            interval=float(self.cfg.get("tailscale_poll_sec", 30.0)),
            os_filter=os_filter or None,
            initial=cached,
        )
        holder["inv"] = inventory
        self.inventory = inventory
        inventory.start()

    def _on_tailnet(self, nodes, error, source=None):
        if self._closing:
            return
        if source is not None and source is not self.inventory:
            return
        self.cfg["_runtime_tailnet_error"] = error
        if error:
            self._log(f"tailscale: {error} (showing the last known list)")
        else:
            self.cfg["_runtime_tailnet"] = nodes
            if nodes != self.cfg.get("tailscale_cache"):
                self.cfg["tailscale_cache"] = nodes
                save_config(self.cfg)
            ip = resolve_local_ip(self.cfg)
            if ip and ip != self.ip:
                self.ip = ip
                self._refresh_identity_label()
        if self.monitor:
            self.monitor.poke()

    def _refresh_identity_label(self):
        try:
            self.id_lbl.configure(text=f"{socket.gethostname()} on {self.ip or 'no-ip'}   ({self.cpus} CPU)")
        except (AttributeError, tk.TclError):
            pass

    def _post(self, fn):
        self._ui_q.put(fn)

    def _drain_ui_q(self):
        if self._closing:
            return
        self._ui_beat = time.monotonic()
        try:
            while True:
                fn = self._ui_q.get_nowait()
                try:
                    fn()
                except tk.TclError:
                    continue
                except Exception as exc:
                    self._log(f"ui task error: {type(exc).__name__}: {exc}")
        except queue.Empty:
            pass
        if not self._closing:
            self.after(25, self._drain_ui_q)

    def report_callback_exception(self, exc, val, tb):
        try:
            self._log("ui callback error: " + "".join(traceback.format_exception(exc, val, tb))[-4000:])
        except Exception:
            pass

    def _start_ui_watchdog(self):
        self._ui_beat = time.monotonic()

        def watch():
            stalled = False
            while not self._closing:
                time.sleep(UI_WATCHDOG_POLL_SEC)
                age = time.monotonic() - self._ui_beat
                if age < UI_STALL_SEC:
                    if stalled:
                        self._log(f"ui watchdog: UI pump running again")
                    stalled = False
                    continue
                if stalled or self._closing:
                    continue
                stalled = True
                names = {t.ident: t.name for t in threading.enumerate()}
                parts = [f"ui watchdog: UI pump stalled {int(age)} s; thread stacks:"]
                main = threading.main_thread().ident
                for ident, frame in sorted(sys._current_frames().items(), key=lambda item: item[0] != main):
                    parts.append(
                        f"--- {names.get(ident, ident)}\n" + "".join(traceback.format_stack(frame, limit=14))
                    )
                self._log("\n".join(parts)[:24000])

        threading.Thread(target=watch, daemon=True, name="UIWatchdog").start()

    def _init_ui_fonts(self):
        self._ui_font_specs = {
            "default": dict(family="Tahoma", size=8, weight="normal"),
            "bold": dict(family="Tahoma", size=8, weight="bold"),
            "value": dict(family="Tahoma", size=9, weight="bold"),
            "small": dict(family="Tahoma", size=7, weight="normal"),
            "mono": dict(family="Consolas", size=9, weight="normal"),
            "mono_bold": dict(family="Consolas", size=9, weight="bold"),
            "diag": dict(family=self._diag_font_family(), size=9, weight="normal"),
        }
        self._ui_font_names = {
            "default": "RCMDefaultFont",
            "bold": "RCMBoldFont",
            "value": "RCMValueFont",
            "small": "RCMSmallFont",
            "mono": "RCMMonoFont",
            "mono_bold": "RCMMonoBoldFont",
            "diag": "RCMDiagnosticFont",
        }
        self._ui_fonts = {}
        for role, name in self._ui_font_names.items():
            spec = self._ui_font_specs[role]
            try:
                font = tkfont.Font(root=self, name=name, exists=True)
            except tk.TclError:
                font = tkfont.Font(root=self, name=name, **spec)
            font.configure(**spec)
            self._ui_fonts[role] = font
        self._diag_font = self._ui_fonts["diag"]

    def _font_name(self, role: str) -> str:
        return self._ui_font_names.get(role, "RCMDefaultFont")

    def _refresh_ui_fonts(self):
        if not getattr(self, "_ui_fonts", None):
            return
        self._ui_font_specs["diag"]["family"] = self._diag_font_family()
        for role, font in self._ui_fonts.items():
            font.configure(**self._ui_font_specs[role])
        self._diag_font = self._ui_fonts["diag"]
        try:
            self._refresh_diag()
        except Exception:
            pass
        for drive in getattr(self, "disk_rows", {}) or {}:
            try:
                self._redraw_disk_bar(drive)
            except Exception:
                pass

    def _refresh_content_fonts(self):
        self._refresh_ui_fonts()

    def _diag_font_family(self) -> str:
        family = str(self.cfg.get("diagnostic_font") or "Consolas")
        return family if family in DIAG_FONT_CHOICES else "Consolas"

    def _diag_font_tuple(self):
        return (self._diag_font_family(), 9)

    def _apply_diag_font(self):
        if not hasattr(self, "diag_canvas"):
            return
        try:
            if getattr(self, "_ui_fonts", None):
                self._ui_font_specs["diag"]["family"] = self._diag_font_family()
                self._ui_fonts["diag"].configure(**self._ui_font_specs["diag"])
                self._diag_font = self._ui_fonts["diag"]
            else:
                self._diag_font = tkfont.Font(root=self, font=self._diag_font_tuple())
            self._refresh_diag()
        except tk.TclError:
            pass

    def _build_ui(self):
        self.admin_lbl = tk.Label(self, text="", bg=RED, fg=WHITE, font=self._font_name("bold"))
        self.admin_lbl.pack(fill="x", side="top")
        self.admin_lbl.pack_forget()
        head = tk.Frame(self, bg=GRAY)
        head.pack(fill="x", padx=8, pady=(8, 4))
        self._head_frame = head
        self.id_lbl = tk.Label(
            head,
            text=f"{socket.gethostname()} on {self.ip or 'no-ip'}   ({self.cpus} CPU)",
            bg=GRAY,
            anchor="w",
            font=self._font_name("bold"),
        )
        self.id_lbl.pack(side="left")
        tk.Label(
            head,
            text=f"v{APP_VERSION} {APP_BUILD_TAG}",
            bg=GRAY,
            fg=GRAY_DKR,
            font=self._font_name("default"),
        ).pack(side="right")
        tabs = tk.Frame(head, bg=GRAY)
        tabs.pack(side="left", padx=(16, 0))
        self._tab_bar = tabs
        self._tab_var = tk.StringVar(master=self, value="nodes")
        for key, text in (("nodes", "Nodes"), ("setup", "Setup")):
            tk.Radiobutton(
                tabs,
                text=text,
                value=key,
                variable=self._tab_var,
                indicatoron=0,
                width=7,
                bd=1,
                padx=2,
                pady=0,
                relief="raised",
                offrelief="raised",
                selectcolor=GRAY_LT,
                font=self._font_name("default"),
                command=lambda k=key: self._show_main_tab(k),
            ).pack(side="left", padx=(0, 2))
        grp1 = tk.LabelFrame(self, text=" Fleet ", bg=GRAY, bd=2, relief="groove", padx=8, pady=6)
        grp1.pack(fill="x", padx=8, pady=4)
        self._fleet_group = grp1
        row1 = tk.Frame(grp1, bg=GRAY)
        row1.pack(fill="x")
        tk.Label(row1, text="PCs:", bg=GRAY, width=8, anchor="w").pack(side="left")
        self.cpu_lbl = tk.Label(
            row1, text="-- / --", bg=GRAY, fg=BLACK, font=self._font_name("value"), anchor="w"
        )
        self.cpu_lbl.pack(side="left")
        self.state_lbl = tk.Label(row1, text="", bg=GRAY, fg=GRAY_DK, anchor="w")
        self.state_lbl.pack(side="left", padx=(8, 0))
        self.temp_lbl = tk.Label(row1, text="", bg=GRAY, fg=BLACK, font=self._font_name("value"), anchor="e")
        self.temp_lbl.pack(side="right")
        row2 = tk.Frame(grp1, bg=GRAY)
        row2.pack(fill="x", pady=(2, 4))
        tk.Label(row2, text="Agents:", bg=GRAY, width=8, anchor="w").pack(side="left")
        self.nodes_lbl = tk.Label(row2, text="-- reporting", bg=GRAY, fg=BLACK, anchor="w")
        self.nodes_lbl.pack(side="left")
        self.sys_lbl = tk.Label(row2, text="", bg=GRAY, fg=BLACK, anchor="e")
        self.sys_lbl.pack(side="right")
        row3 = tk.Frame(grp1, bg=GRAY)
        row3.pack(fill="x", pady=(0, 4))
        tk.Label(row3, text="Net:", bg=GRAY, width=8, anchor="w").pack(side="left")
        self.net_lbl = tk.Label(row3, text="--", bg=GRAY, fg=BLACK, anchor="w")
        self.net_lbl.pack(side="left", fill="x", expand=True)
        diag_wrap = tk.Frame(grp1, bg=GRAY_DK, bd=1, relief="sunken")
        diag_wrap.pack(fill="x", pady=(2, 0))
        self.diag_canvas = tk.Canvas(
            diag_wrap, height=self._board_height(15), bg=BLACK, bd=0, relief="flat", highlightthickness=0
        )
        self.diag_canvas.pack(fill="x")
        self.diag_canvas.bind("<Configure>", lambda _e: self._refresh_diag())
        self._bar_pct = 0.0
        self._bar_color = BLUE98
        grp2 = tk.LabelFrame(self, text=" Connected nodes ", bg=GRAY, bd=2, relief="groove", padx=4, pady=4)
        grp2.pack(fill="both", expand=True, padx=8, pady=4)
        self._nodes_group = grp2
        nodes_head = tk.Frame(grp2, bg=GRAY)
        nodes_head.pack(fill="x")
        self.btn_rdp = tk.Button(nodes_head, text="RDP", width=5, command=self._open_rdp, state="disabled")
        self.btn_rdp.pack(side="right", padx=(4, 0), pady=(0, 1))
        self.nodes_header = tk.Label(
            nodes_head,
            text=self._node_row_header(show_metrics=True),
            bg=GRAY,
            fg=GRAY_DKR,
            anchor="w",
            font=self._font_name("mono"),
        )
        self.nodes_header.pack(side="left", fill="x", expand=True)
        list_wrap = tk.Frame(grp2, bg=GRAY_DK)
        list_wrap.pack(fill="both", expand=True)
        self.nodes_list_wrap = list_wrap
        self.nodes_list = tk.Listbox(
            list_wrap,
            font=self._font_name("mono"),
            bg=WHITE,
            fg=BLACK,
            selectmode="single",
            relief="flat",
            bd=0,
            highlightthickness=0,
            activestyle="none",
            height=5,
        )
        sb = tk.Scrollbar(list_wrap, orient="vertical", command=self.nodes_list.yview)
        xsb = tk.Scrollbar(list_wrap, orient="horizontal", command=self.nodes_list.xview)
        self.nodes_vscroll = sb
        self.nodes_hscroll = xsb
        self.nodes_list.configure(yscrollcommand=sb.set, xscrollcommand=xsb.set)
        sb.pack(side="right", fill="y")
        xsb.pack(side="bottom", fill="x")
        self.nodes_list.pack(side="left", fill="both", expand=True)
        self.nodes_list.bind("<<ListboxSelect>>", self._on_node_select)
        btnrow = tk.Frame(self, bg=GRAY)
        self.btnrow = btnrow
        self._btnrow_outer_pad_x = 8
        btnrow.pack(fill="x", side="bottom", padx=self._btnrow_outer_pad_x, pady=(0, 2), before=grp1)
        utility_row = tk.Frame(btnrow, bg=GRAY)
        utility_row.pack(fill="x", pady=(3, 0))
        tk.Button(utility_row, text="Cleanup...", width=11, command=self._open_process_cleanup).pack(
            side="left"
        )
        tk.Button(utility_row, text="Settings...", width=12, command=self._open_settings).pack(side="right")
        tk.Button(utility_row, text="Logs...", width=8, command=self._open_logs).pack(
            side="right", padx=(4, 0)
        )
        tk.Button(utility_row, text="Fit Screen", width=10, command=self._do_fit_monitor).pack(
            side="right", padx=(4, 0)
        )
        self._build_setup_tab()

    _SETUP_CELLS = {
        "ok": ("✔ OK", GREEN),
        "missing": ("☐ missing", BLACK),
        "warn": ("⚠ check", "#a05000"),
        "error": ("⚠ error", RED),
        "n/a": ("- n/a", GRAY_DK),
        "installing": ("◔ installing", BLUE98),
    }
    _SETUP_ROW_STATES = {
        "offline": "● offline",
        "unsupported": "older RCM",
        "unreachable": "no answer",
        "checking": "…",
    }

    def _build_setup_tab(self):
        frame = tk.LabelFrame(self, text=" Setup ", bg=GRAY, bd=2, relief="groove", padx=6, pady=4)
        self.setup_frame = frame
        top = tk.Frame(frame, bg=GRAY)
        top.pack(fill="x")
        tk.Button(top, text="Refresh", width=9, command=lambda: self._refresh_setup(force=True)).pack(
            side="right", padx=(4, 0)
        )
        tk.Button(top, text="Install all missing", width=17, command=lambda: self._setup_bulk()).pack(
            side="right", padx=(8, 0)
        )
        intro = tk.Label(
            top,
            text="Click a ☐ missing cell to install it on that PC. Click a PC or item name to install it everywhere it is missing. Right-click a cell for more.",
            bg=GRAY,
            fg=GRAY_DKR,
            anchor="w",
            justify="left",
        )
        intro.pack(side="left", fill="x", expand=True)
        intro.bind("<Configure>", lambda e: intro.configure(wraplength=max(120, e.width - 4)))
        login_row = tk.Frame(frame, bg=GRAY)
        login_row.pack(fill="x", pady=(4, 0))
        self.tasks_button = tk.Button(
            login_row, text="Remote Tasks...", width=15, command=self._open_remote_tasks
        )
        self.tasks_button.pack(side="left")
        table_wrap = tk.Frame(frame, bg=GRAY_DK, bd=1, relief="sunken")
        table_wrap.pack(fill="both", expand=True, pady=(4, 4))
        self.setup_table = tk.Frame(table_wrap, bg=WHITE, pady=3)
        self.setup_table.pack(fill="both", expand=True)
        self.setup_detail = tk.Label(frame, text="", bg=GRAY, fg=BLACK, anchor="w", justify="left")
        self.setup_detail.pack(fill="x")
        self.setup_detail.bind(
            "<Configure>", lambda e: self.setup_detail.configure(wraplength=max(200, e.width - 8))
        )
        self.setup_stamp = tk.Label(frame, text="", bg=GRAY, fg=GRAY_DKR, anchor="e")
        self.setup_stamp.pack(fill="x")

    def _show_main_tab(self, key: str):
        if key == getattr(self, "_main_tab", "nodes"):
            return
        groups = (getattr(self, "_fleet_group", None), getattr(self, "_nodes_group", None))
        setup = getattr(self, "setup_frame", None)
        if None in groups or setup is None:
            return
        if key == "setup":
            self._fit_pending_for_nodes = False
            self._nodes_tab_geometry = (int(self.winfo_width()), int(self.winfo_height()))
            for group in groups:
                group.pack_forget()
            setup.pack(fill="both", expand=True, padx=8, pady=4, after=self.btnrow)
            self._main_tab = "setup"
            if not self._setup_initial_requested:
                self._setup_initial_requested = True
                self._refresh_setup(force=True)
            else:
                self._grow_for_setup()
            self._schedule_setup_poll()
        else:
            setup.pack_forget()
            groups[0].pack(fill="x", padx=8, pady=4, after=self.btnrow)
            groups[1].pack(fill="both", expand=True, padx=8, pady=4, after=groups[0])
            self._main_tab = "nodes"
            job = self._setup_poll_job
            self._setup_poll_job = None
            if job is not None:
                self.after_cancel(job)
            saved = getattr(self, "_nodes_tab_geometry", None)
            if getattr(self, "_fit_pending_for_nodes", False):
                self._fit_pending_for_nodes = False
                self.after_idle(lambda: self._fit_to_content(persist=False))
            elif saved:
                try:
                    self.geometry(f"{saved[0]}x{saved[1]}")
                except tk.TclError:
                    pass
        self._tab_var.set(self._main_tab)

    def _grow_for_setup(self):
        if getattr(self, "_main_tab", "nodes") != "setup":
            return
        try:
            self.update_idletasks()
            left, top, work_w, work_h = self._monitor_work_area_for_window()
            frame_h = max(0, int(self.winfo_rooty()) - int(self.winfo_y()))
            max_w = max(1, work_w - 16)
            max_h = max(1, work_h - frame_h - 16)
            have_w = int(self.winfo_width())
            have_h = int(self.winfo_height())
            width = max(have_w, min(int(self.winfo_reqwidth()), max_w))
            height = max(have_h, min(int(self.winfo_reqheight()), max_h))
            if (width, height) != (have_w, have_h):
                x = min(int(self.winfo_x()), left + work_w - width - 8)
                y = min(int(self.winfo_y()), top + work_h - height - frame_h - 8)
                x, y = (max(left, x), max(top, y))
                self.maxsize(
                    max(width, int(self.winfo_screenwidth()) - 40),
                    max(height, int(self.winfo_screenheight()) - 60),
                )
                self.geometry(f"{width}x{height}+{x}+{y}")
        except tk.TclError:
            pass

    def _start_apps_monitor(self):
        if self.apps_monitor is not None:
            return
        try:
            monitor = setup_apps.AppsMonitor(version=APP_VERSION, log=self._log)
            monitor.builtin_actions["register-autostart"] = self._builtin_register_autostart
            monitor.start()
            self.apps_monitor = monitor
        except Exception as exc:
            self._log(f"setup checks unavailable: {type(exc).__name__}: {exc}")

    def _start_task_runner(self):
        if self.task_runner is not None:
            return
        engine = self.alert_engine

        def failed(task_id, code, tail):
            engine.record_event(
                "task-failed", "warn", f"task '{task_id}' failed on {socket.gethostname()} (exit {code})"
            )

        try:
            self.task_runner = remote_tasks.TaskRunner(version=APP_VERSION, log=self._log)
            self.task_runner.on_failure = failed
        except Exception as exc:
            self._log(f"remote tasks unavailable: {type(exc).__name__}: {exc}")

    @staticmethod
    def _board_height(line_h: int) -> int:
        return max(36, line_h * 2 + 7)

    def _open_remote_tasks(self):
        win = self.__dict__.get("_tasks_window")
        try:
            if win is not None and win.winfo_exists():
                win.lift()
                return
        except tk.TclError:
            pass
        runner = self.task_runner
        if runner is None:
            messagebox.showinfo("Remote Tasks", "Remote tasks are unavailable in this session.", parent=self)
            return

        def port() -> int:
            return int(self.cfg.get("temp_port") or 8866)

        self._tasks_window = tasks_ui.TasksWindow(
            self,
            fetch=lambda: fleet_query.gather(
                fleet_node_records(self.cfg),
                "/tasks",
                lambda: {"ok": True, "runs": runner.recent()},
                port=port(),
            ),
            stop=lambda row, run_id: tasks_ui.stop_run(row, run_id, runner, port()),
        )

    def _start_agent_watch(self):
        if _skip_uac_for_tests():
            return

        def loop():
            last, silent = (None, 0)
            while not self._closing:
                for _ in range(int(AGENT_CHECK_SEC)):
                    if self._closing:
                        return
                    time.sleep(1.0)
                last, silent = self._agent_watch_step(last, silent)

        threading.Thread(target=loop, daemon=True, name="AgentWatch").start()

    def _agent_watch_step(self, last, silent: int) -> tuple:
        server = self._temp_srv
        if server is not last:
            silent = 0
        try:
            return (server, self._check_own_agent(silent, server))
        except Exception as exc:
            try:
                self._log(f"agent watch: {type(exc).__name__}: {exc}")
            except Exception:
                pass
            return (server, silent)

    def _check_own_agent(self, silent: int, server=None) -> int:
        server = server or self._temp_srv
        if server is None or self._closing or self._temp_srv is not server:
            return 0
        try:
            requests.get(
                f"http://127.0.0.1:{server.port}/health",
                timeout=AGENT_CHECK_TIMEOUT_SEC,
                proxies={"http": None, "all": None},
            )
            return 0
        except Exception as exc:
            silent += 1
            why = type(exc).__name__
        if silent < AGENT_CHECK_FAILURES:
            return silent
        if self._closing or self._temp_srv is not server:
            return 0
        self._log(f"agent :{server.port} gave no answer {silent} times ({why}); starting it again")
        server.abandon()
        self._post(lambda: self._restart_own_agent(server))
        return 0

    def _restart_own_agent(self, server) -> None:
        if self._closing or self._temp_srv is not server:
            return
        self._temp_srv = None
        self._temp_srv_port = None
        self._agent_was_silent = True
        self._sync_metrics_runtime()
        self._note_agent_restarted()

    def _note_agent_restarted(self) -> None:
        if self._temp_srv is None or not getattr(self, "_agent_was_silent", False):
            return
        try:
            self.alert_engine.record_event(
                "agent-restarted", "warn", "RCM agent stopped answering and was started again"
            )
            self._agent_was_silent = False
        except Exception as exc:
            self._log(f"agent restart alert: {type(exc).__name__}: {exc}")

    def _start_alert_toasts(self):
        if _skip_uac_for_tests():
            return
        picker = alerts.ToastPicker()

        def wanted() -> bool:
            hosts = {str(h).strip().lower() for h in self.cfg.get("alert_toast_hosts") or []}
            return socket.gethostname().lower() in hosts

        def loop():
            while not self._closing:
                try:
                    if wanted():
                        local = self.alert_engine.payload()
                        rows = fleet_query.gather(
                            fleet_node_records(self.cfg),
                            "/alerts",
                            lambda: local,
                            port=int(self.cfg.get("temp_port") or 8866),
                        )
                        merged = alerts.fleet_payload(local, rows, time.time() - 3600)
                        for event in picker.pick(merged.get("events") or []):
                            self._show_alert_toast(event)
                except Exception as exc:
                    self._log(f"alert toasts: {type(exc).__name__}: {exc}")
                for _ in range(ALERT_TOAST_POLL_SEC):
                    if self._closing:
                        return
                    time.sleep(1.0)

        threading.Thread(target=loop, daemon=True, name="AlertToasts").start()

    def _show_alert_toast(self, event: dict) -> None:
        title, message = alerts.toast_text(event)
        self._log(f"alert toast: {title} | {message}")
        tray = self.tray
        if tray is None:
            return
        try:
            tray.notify(message, title)
        except Exception as exc:
            self._log(f"alert toast failed: {type(exc).__name__}: {exc}")

    def _builtin_register_autostart(self) -> str:
        if _skip_uac_for_tests():
            return "skipped (test launch)"

        def remember():
            self.cfg["autostart_login"] = True
            save_config(self.cfg)

        self._post(remember)
        return set_login_autostart(True)

    def _refresh_setup(self, force: bool = False):
        if self._closing:
            return
        if self._setup_busy:
            self._setup_again = True
            return
        self._setup_busy = True
        self._setup_again = False
        gathered_since = time.time()
        try:
            nodes = fleet_node_records(self.cfg)
            port = int(self.cfg.get("temp_port") or 8866)
            monitor = self.apps_monitor
            self._render_setup(self._setup_provisional(nodes, monitor), final=False)

            def work():
                try:
                    if monitor is None:
                        local = {"ok": False, "apps": [], "error": "Setup checks are not running"}
                    else:
                        local = monitor.check_now() if force else monitor.latest()
                    result = setup_apps.fleet_payload(
                        nodes, local, lambda n, path, fn: fleet_query.gather(n, path, fn, port=port)
                    )
                    error = ""
                except Exception as exc:
                    result, error = (None, f"{type(exc).__name__}: {exc}")
                self._post(lambda: self._render_setup(result, error, gathered_since=gathered_since))

            threading.Thread(target=work, daemon=True, name="SetupRefresh").start()
        except Exception as exc:
            self._setup_busy = False
            self._setup_again = False
            self._render_setup(None, f"{type(exc).__name__}: {exc}")

    @staticmethod
    def _setup_item(row: dict, item_id: str) -> Optional[dict]:
        if row.get("state") != "ok":
            return None
        for item in (row.get("data") or {}).get("apps") or []:
            if isinstance(item, dict) and item.get("id") == item_id:
                return item
        return None

    def _setup_can_install(self, row: dict, item_id: str) -> bool:
        item = self._setup_item(row, item_id)
        return bool(item and item.get("state") == "missing" and item.get("installable"))

    def _setup_click(self, row: dict, column: dict, key, message: str):
        self._select_setup_cell(key, message)
        if self._setup_can_install(row, column["id"]):
            self._setup_start(row, column, "install")

    def _setup_menu(self, event, row: dict, column: dict, key, message: str):
        self._select_setup_cell(key, message)
        item = self._setup_item(row, column["id"]) or {}
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(
            label=f"Install {column['label']} on {row.get('name')}",
            state="normal" if self._setup_can_install(row, column["id"]) else "disabled",
            command=lambda: self._setup_start(row, column, "install"),
        )
        menu.add_command(
            label="Remove",
            command=lambda: self._setup_confirm_remove(row, column),
            state="normal" if item.get("removable") and item.get("state") in ("ok", "warn") else "disabled",
        )
        menu.add_separator()
        menu.add_command(label="Re-check", command=lambda: self._refresh_setup(force=True))
        log = str((item.get("job") or {}).get("log_tail") or "")
        menu.add_command(
            label="Show log",
            state="normal" if log else "disabled",
            command=lambda: messagebox.showinfo(
                f"{row.get('name')} / {column['label']}", log[-1500:], parent=self
            ),
        )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _setup_confirm_remove(self, row: dict, column: dict):
        if messagebox.askyesno("Remove", f"Remove {column['label']} from {row.get('name')}?", parent=self):
            self._setup_start(row, column, "uninstall")

    def _setup_bulk(self, pc_name: str = "", item_id: str = ""):
        result = getattr(self, "_setup_last_result", None) or {}
        columns = {c["id"]: c for c in result.get("columns") or []}
        targets = []
        for row in result.get("rows") or []:
            if pc_name and row.get("name") != pc_name:
                continue
            for cid, column in columns.items():
                if item_id and cid != item_id:
                    continue
                if self._setup_can_install(row, cid):
                    targets.append((row, column))
        if not targets:
            messagebox.showinfo("Install", "Nothing to install there.", parent=self)
            return
        listing = "\n".join((f"- {r.get('name')}: {c['label']}" for r, c in targets[:20]))
        more = f"\n... and {len(targets) - 20} more" if len(targets) > 20 else ""
        if messagebox.askyesno("Install", f"Install {len(targets)} item(s)?\n\n{listing}{more}", parent=self):
            for row, column in targets:
                self._setup_start(row, column, "install")

    def _setup_start(self, row: dict, column: dict, op: str):
        name = row.get("name")
        key = (name, column["id"])
        starting = getattr(self, "_setup_starting", None)
        if starting is None:
            starting = self._setup_starting = {}
        starting[key] = time.time()
        verb = "Installing" if op == "install" else "Removing"
        self._select_setup_cell(key, f"{verb} {column['label']} on {name}...")
        port = int(self.cfg.get("temp_port") or 8866)
        monitor = self.apps_monitor

        def work():
            try:
                if row.get("is_self"):
                    res = (
                        monitor.start_job(column["id"], op)
                        if monitor
                        else {"accepted": False, "reason": "unavailable"}
                    )
                else:
                    resp = requests.post(
                        f"http://{row.get('ip')}:{port}/apps/{op}",
                        headers={"X-RCM-Control": "apps-v1"},
                        json={"id": column["id"]},
                        timeout=8,
                        allow_redirects=False,
                    )
                    try:
                        res = resp.json()
                    except ValueError:
                        res = {"accepted": False, "reason": f"HTTP {resp.status_code}"}
                    if resp.status_code == 403 and res.get("reason") == "forbidden":
                        res["reason"] = f"forbidden: add this PC's IP to controller_ips on {name}"
                    elif resp.status_code == 404:
                        res = {
                            "accepted": False,
                            "reason": "that PC runs an older RCM; install the current one there",
                        }
            except Exception as exc:
                res = {"accepted": False, "reason": f"{type(exc).__name__}: {exc}"[:160]}
            self._post(lambda: self._setup_started(key, column, name, op, res))

        threading.Thread(target=work, daemon=True, name="SetupInstall").start()

    def _setup_started(self, key, column: dict, name: str, op: str, res: dict):
        if not res.get("accepted"):
            getattr(self, "_setup_starting", {}).pop(key, None)
            reason = res.get("reason") or "refused"
            detail = res.get("detail") or ""
            self._select_setup_cell(
                key,
                f"{name} / {column['label']}: could not {op} ({reason}{(': ' + detail if detail else '')}).",
            )
            self._log(f"setup: {op} {column['id']} on {name} refused: {reason}")
            return
        self._log(f"setup: {op} {column['id']} on {name} started")
        accepted_started = res.get("started")
        if type(accepted_started) in (int, float) and 0 < accepted_started < float("inf"):
            self._setup_watch_jobs[key] = {"requested": time.time(), "started": accepted_started}
        else:
            self._setup_watch_jobs.pop(key, None)
            self._log(f"setup: {name} has no job identity; use Refresh for completion")
        self._refresh_setup(force=False)
        self._schedule_setup_poll()

    def _setup_poll_needed(self, result=None, gathered_since=None):
        watches = getattr(self, "_setup_watch_jobs", {})
        now = time.time()
        rows = {row.get("name"): row for row in (result or {}).get("rows") or []}
        for key, watch in list(watches.items()):
            elapsed = now - watch["requested"]
            row = rows.get(key[0])
            if elapsed > setup_apps.INSTALL_TIMEOUT_SEC + 30:
                watches.pop(key, None)
            elif result is not None and row is not None:
                item = self._setup_item(row, key[1]) or {}
                job = item.get("job") or {}
                current = job.get("started")
                accepted = watch.get("started")
                newer = (
                    isinstance(current, (int, float))
                    and isinstance(accepted, (int, float))
                    and (current >= accepted)
                )
                fresh_disconnect = (
                    row.get("state") != "ok"
                    and type(gathered_since) in (int, float)
                    and (watch["requested"] < gathered_since < float("inf"))
                )
                if fresh_disconnect or (newer and job.get("state") in ("done", "failed")):
                    watches.pop(key, None)
        return bool(watches)

    def _schedule_setup_poll(self, delay=4000):
        if (
            self._closing
            or self._main_tab != "setup"
            or self._setup_poll_job is not None
            or (not self._setup_poll_needed())
        ):
            return
        self._setup_poll_job = self.after(delay, self._setup_poll)

    def _setup_poll(self):
        self._setup_poll_job = None
        if self._closing or self._main_tab != "setup":
            return
        if not self._setup_poll_needed():
            return
        starting = getattr(self, "_setup_starting", {})
        for key in list(starting):
            if time.time() - starting[key] > 20:
                starting.pop(key, None)
        try:
            if not self._setup_busy:
                self._refresh_setup(force=False)
        finally:
            self._schedule_setup_poll()

    def _select_setup_cell(self, key, message: str):
        self._setup_selected = key
        try:
            self.setup_detail.configure(text=message)
            self.after(120, self._grow_for_setup)
        except tk.TclError:
            pass

    def _setup_provisional(self, nodes, monitor) -> dict:
        local = getattr(monitor, "last", None) or {"apps": []}
        rows = []
        for node in nodes or []:
            row = fleet_query.node_row(node)
            if row["is_self"]:
                row.update(state="ok", data=local)
            elif not node.get("agent"):
                row.update(state="no-agent", data=None)
            elif not node.get("online"):
                row.update(state="offline", data=None)
            else:
                row.update(state="checking", data=None)
            rows.append(row)
        return {"columns": setup_apps.columns(local), "rows": rows}

    def _setup_cell(self, row: dict, column: dict):
        state = row.get("state")
        data = row.get("data") if state == "ok" else None
        apps = {a.get("id"): a for a in (data or {}).get("apps") or [] if isinstance(a, dict)}
        item = apps.get(column["id"])
        if item is None:
            if state == "ok":
                return ("?", GRAY_DK, "This PC's apps.json has no such item yet.")
            text = self._SETUP_ROW_STATES.get(state, state or "?")
            error = (row.get("data") or {}).get("error") if isinstance(row.get("data"), dict) else ""
            reason = {
                "offline": "Tailscale shows this PC offline, so its Setup status is unknown.",
                "unsupported": f"This PC runs an RCM older than {APP_VERSION} (no Setup checks). Install the current RCM there.",
                "unreachable": f"RCM on this PC did not answer ({error}).",
                "checking": "Still asking this PC...",
            }.get(state, error or text)
            return (text, GRAY_DK, reason)
        text, color = self._SETUP_CELLS.get(item.get("state"), ("?", GRAY_DK))
        detail = str(item.get("detail") or "")
        job = item.get("job") or {}
        if (
            (row.get("name"), column["id"]) in getattr(self, "_setup_starting", {})
            and item.get("state") != "installing"
            and (not job.get("finished"))
        ):
            text, color = ("◔ starting", BLUE98)
        elif job.get("state") == "failed" and item.get("state") != "ok":
            text, color = ("⚠ failed", RED)
            detail += f" Last {job.get('op')} failed (exit {job.get('exit_code')}); right-click > Show log."
        try:
            when = time.strftime("%m-%d %H:%M", time.localtime(float(item.get("checked_at"))))
        except (TypeError, ValueError):
            when = ""
        return (text, color, f"{detail} (checked {when})" if when else detail)

    def _render_setup(self, result: Optional[dict], error: str = "", final: bool = True, gathered_since=None):
        if final:
            self._setup_busy = False
            if result is not None:
                self._setup_poll_needed(result, gathered_since=gathered_since)
            if getattr(self, "_setup_again", False) and (not self._closing):
                self._setup_again = False
                self.after_idle(lambda: self._refresh_setup(force=True))
        table = getattr(self, "setup_table", None)
        if table is None:
            return
        try:
            for child in table.winfo_children():
                child.destroy()
            if result is None:
                self.setup_detail.configure(text=f"Setup check failed: {error}")
                self.setup_stamp.configure(text="")
                return
            columns = result.get("columns") or []
            bold = self._font_name("bold")
            if final:
                self._setup_last_result = result
            tk.Label(table, text="PC", bg=WHITE, font=bold, anchor="w").grid(
                row=0, column=0, sticky="w", padx=(6, 10), pady=(2, 2)
            )
            for c, column in enumerate(columns, start=1):
                head = tk.Label(table, text=column["label"], bg=WHITE, font=bold, anchor="w", cursor="hand2")
                head.grid(row=0, column=c, sticky="w", padx=(0, 12), pady=(2, 2))
                head.bind("<Button-1>", lambda _e, cid=column["id"]: self._setup_bulk(item_id=cid))
            selected = getattr(self, "_setup_selected", None)
            selected_message = ""
            r = 0
            for row in result.get("rows") or []:
                if row.get("state") == "no-agent":
                    continue
                r += 1
                name = row.get("name") or row.get("ip") or "?"
                pc = tk.Label(table, text=name, bg=WHITE, anchor="w", cursor="hand2")
                pc.grid(row=r, column=0, sticky="w", padx=(6, 10))
                pc.bind("<Button-1>", lambda _e, n=name: self._setup_bulk(pc_name=n))
                for c, column in enumerate(columns, start=1):
                    text, color, detail = self._setup_cell(row, column)
                    cell = tk.Label(table, text=text, bg=WHITE, fg=color, anchor="w", cursor="hand2")
                    cell.grid(row=r, column=c, sticky="w", padx=(0, 12))
                    message = f"{name} / {column['label']}: {detail}"
                    key = (name, column["id"])
                    if key == selected:
                        selected_message = message
                    cell.bind(
                        "<Button-1>",
                        lambda _e, rw=row, cl=column, m=message, k=key: self._setup_click(rw, cl, k, m),
                    )
                    cell.bind(
                        "<Button-3>",
                        lambda e, rw=row, cl=column, m=message, k=key: self._setup_menu(e, rw, cl, k, m),
                    )
            local = (
                next((row.get("data") for row in result.get("rows") or [] if row.get("is_self")), None) or {}
            )
            notes = list(local.get("problems") or [])
            self.setup_detail.configure(text=selected_message or " ".join(notes))
            self.setup_stamp.configure(
                text="Last check " + time.strftime("%H:%M:%S") if final else "Checking..."
            )
            self._grow_for_setup()
            self.after(120, self._grow_for_setup)
        except tk.TclError:
            pass

    def _set_diag(self, severity: str, line1: str, line2: str = "", display_line1: Optional[str] = None):
        if display_line1 is None:
            display_line1 = line1 or ""
        key = (severity, line1 or "", line2 or "", display_line1 or "")
        if key != getattr(self, "_diag_ticker_key", None):
            self._diag_ticker_offset = 0
            self._diag_ticker_key = key
        self._diag_raw = (severity, line1 or "", line2 or "")
        self._diag_log_line = display_line1 or line1 or ""
        self._refresh_diag()
        self._record_trouble_event(severity, line1 or "", line2 or "")

    def _record_trouble_event(self, severity: str, line1: str, line2: str = ""):
        if severity not in ("WARN", "ERR"):
            return
        diag_key = (line1 or "").split("|", 1)[0].strip()
        key = (severity, diag_key)
        now = time.time()
        if key == self._last_trouble_key and now - self._last_trouble_ts < 180:
            return
        self._last_trouble_key = key
        self._last_trouble_ts = now
        try:
            temp_port = int(self.cfg.get("temp_port") or 8866)
            metrics_open = _tcp_open("127.0.0.1", temp_port)
            rcm_count = _process_count("RayClusterManager.exe")
            view = self._last_view
            if view is None:
                view_summary = "view=<none>"
                node_lines = []
            else:
                view_summary = f"stale={view.stale} online={view.alive_nodes}/{len(view.nodes)} tailnet_error={view.tailnet_error!r} error={view.error!r}"
                node_lines = []
                for n in view.nodes[:12]:
                    temp = n.temp_cpu_pkg if n.temp_cpu_pkg is not None else n.temp_cpu_max
                    metric_age_value = getattr(n, "metrics_age_sec", None)
                    metric_age = f"{metric_age_value:.1f}s" if metric_age_value is not None else "--"
                    node_lines.append(
                        f"    - {n.name or n.hostname or n.ip}: ip={n.ip} os={n.os or '--'} alive={n.alive} cpu={n.os_cpu_pct} temp={temp} ram={n.ram_used_gb}/{n.ram_total_gb} metrics_error={n.metrics_error or '--'} metrics_age={metric_age}"
                    )
            recent = _current_session_log(_tail_text(LOG_PATH, max_bytes=12000))
            recent_lines = recent.splitlines()[-30:]
            record = [
                time.strftime("%Y-%m-%d %H:%M:%S ") + f"[{severity}] RCM_DIAG_EVENT\n",
                f"diagnosis: {line1.strip()}\n",
            ]
            if line2:
                record.append(f"next: {line2.strip()}\n")
            record.extend(
                [
                    f"context: version={APP_VERSION} build={APP_BUILD_DATE} local_ip={self.ip} local_cpus={self.cpus}\n",
                    f"agent: 127.0.0.1:{temp_port} open={metrics_open} rcm_processes={rcm_count}\n",
                    f"fleet_view: {view_summary}\n",
                ]
            )
            if node_lines:
                record.extend(["nodes:\n", "\n".join(node_lines) + "\n"])
            if recent_lines:
                record.append("recent_rcm_log_tail:\n")
                record.extend((f"    {line}\n" for line in recent_lines))
            record.append("\n")
            _append_log_record(TROUBLE_LOG_PATH, "".join(record))
        except Exception:
            pass

    def diagnostic_snapshot_text(self) -> str:
        try:
            severity, line1, line2 = self._diag_raw
        except Exception:
            severity, line1, line2 = ("", "", "")
        temp_port = int(self.cfg.get("temp_port") or 8866)
        view = self._last_view
        rows = [
            f"RCM v{APP_VERSION} build {APP_BUILD_DATE} {APP_BUILD_TAG}",
            f"binary: {current_binary_path()}",
            f"sha256: {file_sha256(current_binary_path())}",
            f"host: {socket.gethostname()}  local_ip: {self.ip}  cpus: {self.cpus}",
            f"diag: [{severity}] {line1}",
            f"board_line1: {getattr(self, '_diag_log_line', '')}",
        ]
        if line2:
            rows.append(f"next: {line2}")
        rows.append(f"agent: local :{temp_port} open={_tcp_open('127.0.0.1', temp_port)}")
        if view is None:
            rows.append("fleet: <no view yet>")
        else:
            rows.append(
                f"fleet: online={view.alive_nodes}/{len(view.nodes)} stale={view.stale} tailnet_error={view.tailnet_error!r} error={view.error!r}"
            )
            if view.net_down_bps is not None:
                rows.append(
                    f"net all: down={self._rate_text(view.net_down_bps)} up={self._rate_text(view.net_up_bps)} used={self._bytes_text(view.net_down_total_bytes)}/{self._bytes_text(view.net_up_total_bytes)} duration={self._duration_text(view.net_uptime_sec)}"
                )
            rows.append("nodes:")
            for n in view.nodes[:16]:
                temp = n.temp_cpu_max if n.temp_cpu_max is not None else n.temp_cpu_pkg
                metric_age_value = getattr(n, "metrics_age_sec", None)
                metric_age = f"{metric_age_value:.1f}s" if metric_age_value is not None else "--"
                rows.append(
                    f"  - {n.name or n.hostname or n.ip}: ip={n.ip} os={n.os or '--'} alive={n.alive} last_seen={n.last_seen or '--'} cpu={n.os_cpu_pct} ram={n.ram_used_gb}/{n.ram_total_gb} temp={temp} gpu={n.temp_gpu} gpu_use={n.gpu_load_pct} net={self._rate_text(n.net_down_bps)}/{self._rate_text(n.net_up_bps)} uptime={self._duration_text(n.metrics_uptime_sec)} conn={n.conn_label or '--'} metrics_error={n.metrics_error or '--'} metrics_age={metric_age}"
                )
        return "\n".join(rows)

    def _fit_diag_line(self, line: str, pixel_width: int) -> str:
        line = (line or "").replace("\r", " ").replace("\n", " ").strip()
        if not line:
            return ""
        try:
            if self._diag_font is None:
                self._diag_font = tkfont.Font(root=self, font=self._diag_font_tuple())
            measure = self._diag_font.measure
            if measure(line) <= pixel_width:
                return line
            ell = "..."
            if measure(ell) >= pixel_width:
                return ell
            lo, hi = (0, len(line))
            while lo < hi:
                mid = (lo + hi + 1) // 2
                candidate = line[:mid].rstrip() + ell
                if measure(candidate) <= pixel_width:
                    lo = mid
                else:
                    hi = mid - 1
            return line[:lo].rstrip() + ell if lo > 0 else ell
        except tk.TclError:
            return line[:96]

    def _clip_diag_line(self, line: str, pixel_width: int) -> str:
        line = (line or "").replace("\r", " ").replace("\n", " ").strip()
        if not line:
            return ""
        try:
            if self._diag_font is None:
                self._diag_font = tkfont.Font(root=self, font=self._diag_font_tuple())
            measure = self._diag_font.measure
            if measure(line) <= pixel_width:
                return line
            lo, hi = (0, len(line))
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if measure(line[:mid]) <= pixel_width:
                    lo = mid
                else:
                    hi = mid - 1
            return line[:lo].rstrip()
        except tk.TclError:
            return line[:96]

    def _duration_text(self, seconds) -> str:
        if seconds is None:
            return "--"
        try:
            secs = max(0, int(float(seconds)))
        except Exception:
            return "--"
        if secs < 60:
            return f"{secs}s"
        mins = secs // 60
        if mins < 60:
            return f"{mins}m"
        hours = mins // 60
        rem_m = mins % 60
        if hours < 24:
            return f"{hours}h{rem_m:02d}m"
        days = hours // 24
        rem_h = hours % 24
        return f"{days}d{rem_h}h"

    def _diag_info_text(self) -> str:
        view = self._last_view
        if view is None or not view.nodes:
            return f"RCM v{APP_VERSION} waiting for the Tailscale device list"
        parts = [f"PCs {view.alive_nodes}/{len(view.nodes)} online"]
        if view.net_down_bps is not None:
            used = (
                f"{self._bytes_text(view.net_down_total_bytes)}/{self._bytes_text(view.net_up_total_bytes)}"
            )
            duration = self._duration_text(view.net_uptime_sec)
            parts.append(f"Used {used} {duration}")
        conn = ""
        for n in view.nodes:
            if n.is_this and n.conn_label:
                conn = n.conn_label
                break
        if not conn:
            for n in view.nodes:
                if n.alive and n.conn_label:
                    conn = n.conn_label
                    break
        if conn:
            parts.append(f"Conn {conn}")
        return " | ".join(parts)

    def _scroll_diag_line(self, text: str, pixel_width: int) -> str:
        text = (text or "").replace("\r", " ").replace("\n", " ").strip()
        if not text:
            return ""
        try:
            if self._diag_font is None:
                self._diag_font = tkfont.Font(root=self, font=self._diag_font_tuple())
            measure = self._diag_font.measure
            if measure(text) <= pixel_width:
                return text
            char_w = max(1, int(measure("M") or 8))
            visible = max(8, int(pixel_width / char_w) + 3)
            source = "   " + text + "   "
            offset = int(getattr(self, "_diag_ticker_offset", 0)) % len(source)
            chunk = (source[offset:] + source[:offset] + source)[:visible]
            return self._clip_diag_line(chunk, pixel_width)
        except tk.TclError:
            return text[:96]

    def _next_board_line(self) -> str:
        feed = getattr(self, "_board_feed", None)
        if feed is not None:
            try:
                line = str(feed.next_line() or "").strip()
                if line:
                    return line
            except Exception:
                pass
        return "RCM RADIO :: the black rectangle is warming up its pixels."

    def _radio_head(self, text: str) -> str:
        text = (text or "").strip()
        if not text:
            return ""
        if "::" in text:
            text = text.split("::", 1)[0].strip()
        return text.split(" ", 1)[0].upper()

    def _next_radio_segment(self) -> str:
        for _ in range(8):
            line = self._next_board_line()
            head = self._radio_head(line)
            if head and head in self._radio_recent_heads[-2:]:
                continue
            self._radio_recent_heads.append(head)
            self._radio_recent_heads = self._radio_recent_heads[-6:]
            return line
        line = self._next_board_line()
        head = self._radio_head(line)
        if head:
            self._radio_recent_heads.append(head)
            self._radio_recent_heads = self._radio_recent_heads[-6:]
        return line

    def _measure_diag_text(self, text: str) -> int:
        try:
            if self._diag_font is None:
                self._diag_font = tkfont.Font(root=self, font=self._diag_font_tuple())
            return int(self._diag_font.measure(text or ""))
        except tk.TclError:
            return max(1, len(text or "") * 8)

    def _radio_segment_limit(self, pixel_width: int) -> int:
        return max(1600, int(max(1, pixel_width) * 4))

    def _radio_segment_display(self, text: str, pixel_width: int) -> str:
        text = (text or "").replace("\r", " ").replace("\n", " ")
        text = " ".join(text.split())
        if not text:
            text = "RCM RADIO :: waiting for the next packet of trivia."
        return self._clip_diag_line(text, self._radio_segment_limit(pixel_width))

    def _radio_segment_width(self, text: str, pixel_width: int) -> int:
        display = self._radio_segment_display(text, pixel_width)
        return max(1, self._measure_diag_text(display + self._radio_separator))

    def _queue_radio_notice(self, text: str):
        notice = " ".join(str(text or "").split())
        if not notice:
            return
        now = time.time()
        if (
            notice == self._radio_notice_last
            and now - self._radio_notice_ts < self._radio_notice_cooldown_sec
        ):
            return
        if notice in self._radio_segments:
            return
        self._radio_notice_last = notice
        self._radio_notice_ts = now
        self._radio_segments.append(notice)

    def _ensure_radio_segments(self, pixel_width: int):
        target_w = max(240, pixel_width * 3)
        if not self._radio_segments:
            self._radio_segments.append(self._next_radio_segment())
        width = sum((self._radio_segment_width(s, pixel_width) for s in self._radio_segments))
        while width < target_w:
            self._radio_segments.append(self._next_radio_segment())
            width += self._radio_segment_width(self._radio_segments[-1], pixel_width)

    def _advance_radio_scroll(self, pixel_width: int):
        self._ensure_radio_segments(pixel_width)
        self._radio_scroll_px += 7
        while len(self._radio_segments) > 1:
            first_w = self._radio_segment_width(self._radio_segments[0], pixel_width)
            if self._radio_scroll_px < first_w:
                break
            self._radio_scroll_px -= first_w
            self._radio_segments.pop(0)
        self._ensure_radio_segments(pixel_width)

    def _radio_ribbon_text(self, pixel_width: int) -> str:
        self._ensure_radio_segments(pixel_width)
        return self._radio_separator.join(
            (self._radio_segment_display(s, pixel_width) for s in self._radio_segments)
        )

    def _draw_radio_ribbon(self, canvas, x: int, y: int, pixel_width: int):
        self._ensure_radio_segments(pixel_width)
        cur_x = x - int(self._radio_scroll_px)
        end_x = x + pixel_width + 32
        sep_w = self._measure_diag_text(self._radio_separator)
        for segment in list(self._radio_segments):
            display = self._radio_segment_display(segment, pixel_width)
            seg_w = self._measure_diag_text(display)
            if cur_x + seg_w >= x - 16:
                canvas.create_text(cur_x, y, anchor="nw", text=display, fill="#b8d878", font=self._diag_font)
            cur_x += seg_w
            if cur_x >= x - sep_w and cur_x <= end_x:
                canvas.create_text(
                    cur_x, y, anchor="nw", text=self._radio_separator, fill="#6f986f", font=self._diag_font
                )
            cur_x += sep_w
            if cur_x > end_x:
                break

    def _diag_display_lines(
        self, severity: str, line1: str, line2: str, pixel_width: int
    ) -> tuple[str, str, str]:
        diag = getattr(self, "_diag_log_line", "") or line1 or self._diag_info_text()
        return (self._fit_diag_line(diag, pixel_width), "", "")

    def _schedule_diag_tick(self):
        if self._closing or getattr(self, "_diag_tick_job", None) is not None:
            return
        try:
            self._diag_tick_job = self.after(350, self._diag_tick)
        except tk.TclError:
            self._diag_tick_job = None

    def _diag_tick(self):
        self._diag_tick_job = None
        if self._closing:
            return
        self._diag_ticker_offset += 1
        try:
            width = max(32, self.diag_canvas.winfo_width() - 12)
            self._advance_radio_scroll(width)
        except Exception:
            pass
        self._refresh_diag()

    def _refresh_diag(self):
        severity, line1, line2 = self._diag_raw
        colors = {"OK": GREEN, "WARN": "#d0a000", "ERR": RED, "STOP": GRAY_LT, "RUN": "#40c0ff"}
        fg = colors.get(severity, GREEN)
        try:
            c = self.diag_canvas
            if self._diag_font is None:
                self._diag_font = tkfont.Font(root=self, font=self._diag_font_tuple())
            line_h = max(15, int(self._diag_font.metrics("linespace") or 15))
            wanted_h = self._board_height(line_h)
            if int(c.cget("height") or 0) != wanted_h:
                c.configure(height=wanted_h)
            c.delete("all")
            pad_x = 4
            width = max(32, c.winfo_width() - pad_x * 2 - 4)
            fitted1, _scene_line, fitted3 = self._diag_display_lines(severity, line1, line2, width)
            y0 = 2
            c.create_text(pad_x, y0, anchor="nw", text=fitted1, fill=fg, font=self._diag_font)
            if severity not in ("OK", "STOP") and line2:
                priority = str(line2 or "").strip()
                self._queue_radio_notice(priority)
            self._draw_radio_ribbon(c, pad_x, y0 + line_h, width)
        except tk.TclError:
            pass
        self._schedule_diag_tick()

    def _update_diag(self, view: Optional[FleetView], state: str = ""):
        try:
            now = time.time()
            if now - self._diag_probe_ts > 5:
                temp_port = int(self.cfg.get("temp_port") or 8866)
                self._diag_probe = (
                    _tcp_open("127.0.0.1", temp_port),
                    _process_count("RayClusterManager.exe"),
                )
                self._diag_probe_ts = now
            metrics_open, rcm_count = self._diag_probe
            severity, line1, line2 = diagnose_fleet_state(
                view, metrics_open=metrics_open, rcm_count=rcm_count
            )
            self._set_diag(severity, line1, line2)
        except Exception as exc:
            self._set_diag("WARN", "DIAG WARN diagnostic console failed", f"NEXT {type(exc).__name__}: {exc}")

    def _log(self, msg):
        line = time.strftime("[%H:%M:%S] ") + msg
        try:
            print(line)
        except Exception:
            pass
        try:
            _append_log_record(LOG_PATH, time.strftime("%Y-%m-%d ") + line + "\n")
        except Exception:
            pass

    def _start_monitor(self):
        if self.monitor:
            self.monitor.stop()
        self._mon_gen += 1
        gen = self._mon_gen
        self.monitor = FleetMonitor(self.cfg, lambda v: self._on_view(v, gen))
        self.monitor.start()

    def _on_view(self, view, gen=0):
        if gen != self._mon_gen:
            return
        try:
            if (
                not view.error
                and (not view.stale)
                and (not view.tailnet_error or all((n.is_this for n in view.nodes)))
            ):
                self.alert_engine.observe(
                    [
                        {
                            "name": n.name or n.hostname,
                            "hostname": n.hostname,
                            "ip": n.ip,
                            "alive": n.alive,
                            "agent": n.agent,
                            "is_this": n.is_this,
                            "metrics_error": n.metrics_error,
                            "temp_cpu_pkg": n.temp_cpu_pkg,
                            "disks": n.disks,
                        }
                        for n in view.nodes
                    ]
                )
        except Exception as exc:
            self._log(f"alerts: {type(exc).__name__}: {exc}")
        self._post(lambda: self._render(view))

    def _render(self, view: FleetView):
        if self._closing or not self.cpu_lbl.winfo_exists():
            return
        self._last_view = view
        alive = view.alive_nodes
        tot_n = len(view.nodes)
        reporting = sum(
            (
                1
                for n in view.nodes
                if n.agent
                and (n.os_cpu_pct is not None or n.temp_cpu_pkg is not None or n.temp_cpu_max is not None)
            )
        )
        agents = sum((1 for n in view.nodes if n.agent))
        busy = bool(getattr(self, "_busy", False))
        if tot_n == 0:
            self.cpu_lbl.configure(text="-- / --", fg=GRAY_DK)
            self.nodes_lbl.configure(text="-- reporting", fg=GRAY_DK)
            self.temp_lbl.configure(text="CPU --", fg=GRAY_DK)
            self.sys_lbl.configure(text="RAM --", fg=GRAY_DK)
            self.net_lbl.configure(text="--", fg=GRAY_DK)
        else:
            self.cpu_lbl.configure(text=f"{alive} / {tot_n} online", fg=BLACK)
            self.nodes_lbl.configure(
                text=f"{reporting} / {agents} RCM agents reporting", fg=BLACK if reporting else GRAY_DK
            )
            self._render_system_summary(view)
        if not busy:
            if view.tailnet_error:
                self.state_lbl.configure(text="(Tailscale unavailable - last known list)", fg="#a06000")
            else:
                self.state_lbl.configure(text="", fg=GRAY_DK)
            self._update_diag(view)
        self._render_nodes(view.nodes)
        self._render_selected_disks()
        if not self._layout_fit_done and view.nodes:
            self._fit_main_geometry(force=True)
            self._layout_fit_done = True
        if view.nodes and len(view.nodes) != getattr(self, "_fit_node_count", 0):
            self._fit_node_count = len(view.nodes)
            self.after_idle(lambda: self._fit_to_content(persist=False))
        tray_extra = ""
        if view.max_temp_c is not None:
            tray_extra = f" · max {int(round(view.max_temp_c))}°C"
        sys_extra = ""
        if self.cfg.get("metrics_enabled", True):
            if view.os_cpu_avg_pct is not None:
                sys_extra += f" · CPU {int(round(view.os_cpu_avg_pct))}%"
            if view.ram_pct is not None:
                sys_extra += f" · RAM {int(round(view.ram_pct))}%"
        self._refresh_tray_title(f"{alive}/{tot_n} PCs online{sys_extra}{tray_extra}")

    def _render_system_summary(self, view: FleetView):
        metrics_on = self.cfg.get("metrics_enabled", True)
        temp_on = self.cfg.get("temp_enabled", True)
        cpu_parts = []
        if metrics_on and view.os_cpu_avg_pct is not None:
            cpu_parts.append(f"CPU {int(round(view.os_cpu_avg_pct))}%")
        elif metrics_on:
            cpu_parts.append("CPU --")
        if temp_on and view.max_temp_c is not None:
            node_part = f" ({view.max_temp_node})" if view.max_temp_node else ""
            cpu_parts.append(f"{int(round(view.max_temp_c))}°C{node_part}")
        elif temp_on:
            cpu_parts.append("Temp --")
        ram_text = "" if not metrics_on else "RAM --"
        if not metrics_on:
            ram_text = ""
        elif view.ram_used_gb is None or view.ram_total_gb is None:
            ram_text = "RAM --"
        elif metrics_on:
            ram_text = f"RAM {int(round(view.ram_used_gb))}/{int(round(view.ram_total_gb))}G"
        cpu_color = BLACK
        ram_color = BLACK
        ram_crit = float(self.cfg.get("ram_critical_pct", 95))
        ram_warn = float(self.cfg.get("ram_warn_pct", 85))
        cpu_crit = float(self.cfg.get("os_cpu_critical_pct", 95))
        cpu_warn = float(self.cfg.get("os_cpu_warn_pct", 80))
        temp_crit = float(self.cfg.get("temp_critical_c", 100))
        temp_warn = float(self.cfg.get("temp_warn_c", 80))
        if (
            view.os_cpu_avg_pct is not None
            and view.os_cpu_avg_pct >= cpu_crit
            or (view.max_temp_c is not None and view.max_temp_c >= temp_crit)
        ):
            cpu_color = RED
        elif (
            view.os_cpu_avg_pct is not None
            and view.os_cpu_avg_pct >= cpu_warn
            or (view.max_temp_c is not None and view.max_temp_c >= temp_warn)
        ):
            cpu_color = "#a06000"
        if view.ram_pct is not None and view.ram_pct >= ram_crit:
            ram_color = RED
        elif view.ram_pct is not None and view.ram_pct >= ram_warn:
            ram_color = "#a06000"
        try:
            self.temp_lbl.configure(text="  ".join(cpu_parts), fg=cpu_color)
            self.sys_lbl.configure(text=ram_text, fg=ram_color)
            self.net_lbl.configure(
                text=self._cluster_net_text(view, metrics_on=metrics_on),
                fg=BLACK if view.net_down_bps is not None else GRAY_DK,
            )
        except tk.TclError:
            pass

    def _render_nodes(self, nodes):
        sel = self.nodes_list.curselection()
        shown = getattr(self, "_displayed_nodes", None) or []
        sel_ip = shown[sel[0]].ip if sel and sel[0] < len(shown) else None
        self._displayed_nodes = list(nodes)
        temp_warn = float(self.cfg.get("temp_warn_c", 80))
        temp_crit = float(self.cfg.get("temp_critical_c", 100))
        ram_warn = float(self.cfg.get("ram_warn_pct", 85))
        ram_crit = float(self.cfg.get("ram_critical_pct", 95))
        cpu_warn = float(self.cfg.get("os_cpu_warn_pct", 80))
        cpu_crit = float(self.cfg.get("os_cpu_critical_pct", 95))
        disk_warn = float(self.cfg.get("disk_warn_pct", 85))
        disk_crit = float(self.cfg.get("disk_critical_pct", 95))
        show_metrics = self.cfg.get("metrics_enabled", True)
        self._node_cols = self._node_col_widths(nodes, show_metrics)
        try:
            self.nodes_header.configure(text=self._node_row_header(show_metrics=show_metrics))
        except tk.TclError:
            pass
        self.nodes_list.delete(0, "end")
        for n in nodes:
            t = n.temp_cpu_max if n.temp_cpu_max is not None else n.temp_cpu_pkg
            disk_pct = self._node_disk_max_pct(n) if show_metrics else None
            line = self._node_row_line(n, t, show_metrics=show_metrics)
            self.nodes_list.insert("end", line)
            idx = self.nodes_list.size() - 1
            if not n.alive:
                self.nodes_list.itemconfigure(idx, foreground=GRAY_DK)
            elif t is not None and t >= temp_crit:
                self.nodes_list.itemconfigure(idx, foreground=RED)
            elif show_metrics and n.ram_pct is not None and (n.ram_pct >= ram_crit):
                self.nodes_list.itemconfigure(idx, foreground=RED)
            elif show_metrics and n.os_cpu_pct is not None and (n.os_cpu_pct >= cpu_crit):
                self.nodes_list.itemconfigure(idx, foreground=RED)
            elif show_metrics and disk_pct is not None and (disk_pct >= disk_crit):
                self.nodes_list.itemconfigure(idx, foreground=RED)
            elif t is not None and t >= temp_warn:
                self.nodes_list.itemconfigure(idx, foreground="#a06000")
            elif show_metrics and n.ram_pct is not None and (n.ram_pct >= ram_warn):
                self.nodes_list.itemconfigure(idx, foreground="#a06000")
            elif show_metrics and n.os_cpu_pct is not None and (n.os_cpu_pct >= cpu_warn):
                self.nodes_list.itemconfigure(idx, foreground="#a06000")
            elif show_metrics and disk_pct is not None and (disk_pct >= disk_warn):
                self.nodes_list.itemconfigure(idx, foreground="#a06000")
            elif show_metrics and self._metrics_degraded(n):
                self.nodes_list.itemconfigure(idx, foreground="#a06000")
            elif n.is_this:
                self.nodes_list.itemconfigure(idx, foreground=BLUE98)
        for idx, n in enumerate(nodes):
            if sel_ip and n.ip == sel_ip:
                self.nodes_list.selection_set(idx)
                break
        self._update_rdp_button()

    def _node_col_widths(self, nodes, show_metrics=True):
        widths = {
            "name": len("Node"),
            "ram": len("RAM"),
            "disk": max(len("Disk C:/SSD"), NODE_DISK_COL_WIDTH),
            "use": NODE_USE_COL_WIDTH,
            "temp": NODE_TEMP_COL_WIDTH,
            "power": NODE_POWER_COL_WIDTH,
            "ping": NODE_PING_COL_WIDTH,
            "conn": len("Cn"),
        }
        if show_metrics:
            for n in nodes:
                widths["name"] = max(widths["name"], len(self._node_name(n)))
                widths["use"] = max(widths["use"], len(self._node_use_text(n, self._pct_text(n.os_cpu_pct))))
                temp = n.temp_cpu_max if n.temp_cpu_max is not None else n.temp_cpu_pkg
                widths["temp"] = max(widths["temp"], len(self._node_temp_text(n, temp)))
                widths["ram"] = max(widths["ram"], len(self._ram_text(n)))
                widths["disk"] = max(widths["disk"], len(self._node_disk_text(n)))
                widths["power"] = max(widths["power"], len(self._node_power_text(n)))
                if n.ram_total_gb:
                    ram_total = self._gb_text(n.ram_total_gb)
                    widths["ram"] = max(widths["ram"], min(2 * len(ram_total) + 1, 6))
                widths["conn"] = max(widths["conn"], len(self._node_conn_text(n)))
        previous = getattr(self, "_node_cols", None) or {}
        for key in widths:
            widths[key] = max(widths[key], int(previous.get(key, 0)))
        return widths

    def _node_col(self, key, fallback):
        cols = getattr(self, "_node_cols", None) or {}
        try:
            value = int(cols.get(key, fallback))
        except (TypeError, ValueError):
            return fallback
        return value if value > 0 else fallback

    def _node_row_header(self, show_metrics=True):
        if show_metrics:
            return f"   {'Node':<{self._node_col('name', NODE_COL_WIDTH)}} | {'C/G%':<{self._node_col('use', NODE_USE_COL_WIDTH)}} {'Tmp':<{self._node_col('temp', NODE_TEMP_COL_WIDTH)}} | {'RAM':<{self._node_col('ram', NODE_RAM_COL_WIDTH)}} | {'Disk C:/SSD':<{self._node_col('disk', NODE_DISK_COL_WIDTH)}} | {'CPU/GPU W':<{self._node_col('power', NODE_POWER_COL_WIDTH)}} | {'Png':<{self._node_col('ping', NODE_PING_COL_WIDTH)}} | {'Cn':<{self._node_col('conn', NODE_CONN_COL_WIDTH)}}"
        return f"   {'Node':<{NODE_COL_WIDTH}} Temp"

    def _node_name(self, n):
        base = str(n.name or n.hostname or n.ip or "")
        if n.is_this:
            return base + "(me)"
        return base

    def _pct_text(self, value):
        if value is None:
            return "--"
        try:
            v = int(round(float(value)))
        except Exception:
            return "--"
        return f"{min(v, 999)}%"

    def _gb_text(self, value):
        if value is None:
            return "--"
        try:
            v = float(value)
        except Exception:
            return "--"
        if v < 1000:
            return str(int(round(v)))
        return f"{v / 1024:.1f}".rstrip("0").rstrip(".") + "T"

    def _bytes_text(self, value):
        if value is None:
            return "--"
        try:
            v = max(0.0, float(value))
        except Exception:
            return "--"
        units = ("B", "K", "M", "G", "T")
        idx = 0
        while v >= 1024 and idx < len(units) - 1:
            v /= 1024.0
            idx += 1
        if idx == 0:
            return f"{int(round(v))}{units[idx]}"
        if v < 10:
            return f"{v:.1f}{units[idx]}".rstrip("0").rstrip(".")
        return f"{int(round(v))}{units[idx]}"

    def _rate_text(self, bps):
        text = self._bytes_text(bps)
        return "--" if text == "--" else f"{text}/s"

    def _cluster_net_text(self, view, metrics_on=True):
        if not metrics_on:
            return "metrics off"
        if view.net_down_bps is None or view.net_up_bps is None:
            return "All Dn -- Up --  Used --/--"
        down = self._rate_text(view.net_down_bps)
        up = self._rate_text(view.net_up_bps)
        total_down = self._bytes_text(view.net_down_total_bytes)
        total_up = self._bytes_text(view.net_up_total_bytes)
        duration = self._duration_text(view.net_uptime_sec)
        suffix = f" {duration}" if duration != "--" else ""
        return f"All Dn {down} Up {up}  Used {total_down}/{total_up}{suffix}"

    def _node_net_text(self, n):
        if n.net_down_bps is None or n.net_up_bps is None:
            return "--/--"
        return f"{self._bytes_text(n.net_down_bps)}/{self._bytes_text(n.net_up_bps)}"[:NODE_NET_COL_WIDTH]

    def _node_sensors_fresh(self, n):
        return n.alive and (not self._metrics_degraded(n)) and (not n.metrics_error) and (not n.temp_error)

    def _node_use_text(self, n, cpu_text):
        gpu = _num_or_none(getattr(n, "gpu_load_pct", None)) if self._node_sensors_fresh(n) else None
        cpu = cpu_text[:-1] if cpu_text.endswith("%") else cpu_text
        if gpu is None or not 0 <= gpu <= 100:
            return cpu
        return f"{cpu}/{int(round(gpu))}"

    def _node_temp_text(self, n, temp_value):
        cpu = "--" if temp_value is None else f"{int(round(temp_value))}"
        gpu = _num_or_none(getattr(n, "temp_gpu", None)) if n.alive else None
        if gpu is None or not 0 < gpu < 150:
            return f"{cpu}°"
        if not self._node_sensors_fresh(n):
            return f"{cpu}/--°"
        text = f"{cpu}/{int(round(gpu))}"
        return text if len(text) >= NODE_TEMP_MAX_WIDTH else text + "°"

    def _node_power_text(self, n):
        fresh = self._node_sensors_fresh(n)

        def cell(value):
            number = _num_or_none(value) if fresh else None
            if number is None or not math.isfinite(number) or number < 0:
                return "--"
            if number >= 9999.5:
                return ">9999"
            return str(int(round(number)))

        cpu, gpu = (f"{cell(n.cpu_power_w):>3}", cell(n.gpu_power_w))
        text = f"{cpu} / {gpu}"
        return text if len(text) <= NODE_POWER_COL_WIDTH else f"{cpu} /{gpu}"

    def _node_ping_text(self, n):
        if getattr(n, "is_this", False):
            return "loc"
        ping = getattr(n, "ping_ms", None)
        if ping is None:
            return "--"
        try:
            return str(int(round(float(ping))))[:NODE_PING_COL_WIDTH]
        except (TypeError, ValueError):
            return "--"

    def _node_conn_text(self, n):
        label = str(getattr(n, "conn_label", "") or "").strip()
        if not label and (not getattr(n, "agent", True)):
            label = str(getattr(n, "os", "") or "")
        if not label:
            return "--"
        return label[:NODE_CONN_COL_WIDTH]

    def _ram_text(self, n):
        if n.ram_used_gb is None or not n.ram_total_gb:
            return "--"
        text = f"{self._gb_text(n.ram_used_gb)}/{self._gb_text(n.ram_total_gb)}"
        return text[:6]

    def _node_disk_text(self, n):
        data = self._disk_for(n, "C:") or {}
        pct = _num_or_none(data.get("pct")) if data.get("present") else None
        pct = pct if pct is not None and math.isfinite(pct) else None
        pct_text = " --" if pct is None else f"{max(0, min(100, int(round(pct)))):>3}"
        temp = _temperature(data.get("temperature_c"))
        temp_text = "--" if temp is None else str(int(round(temp)))
        mark = "*" if data.get("active") else " "
        return f"C{mark}{pct_text}% {temp_text}°"[:NODE_DISK_COL_WIDTH]

    def _node_disk_max_pct(self, n):
        vals = []
        for drive in ("C:",):
            data = self._disk_for(n, drive)
            if data and data.get("present"):
                pct = _num_or_none(data.get("pct"))
                if pct is not None:
                    vals.append(pct)
        return max(vals) if vals else None

    def _metrics_degraded(self, n):
        if not getattr(n, "alive", False):
            return False
        if getattr(n, "metrics_stale_sec", None) is not None:
            return True
        if getattr(n, "os_cpu_pct", None) is not None:
            return False
        return bool(str(getattr(n, "metrics_error", "") or "").strip())

    def _stale_age_text(self, seconds):
        try:
            v = max(0.0, float(seconds))
        except (TypeError, ValueError):
            return "--"
        for limit, div, suffix in ((60, 1, "s"), (3600, 60, "m"), (86400, 3600, "h")):
            if v < limit:
                return f"{int(v // div)}{suffix}"
        return f"{min(99, int(v // 86400))}d"

    def _node_row_line(self, n, temp_value, show_metrics=True):
        dot = "●" if n.alive else "○"
        degraded = show_metrics and self._metrics_degraded(n)
        if degraded:
            dot = "◐"
        name = self._node_name(n)
        temp_text = self._node_temp_text(n, temp_value)
        cpu_text = self._pct_text(n.os_cpu_pct)
        if not n.alive:
            seen = _last_seen_age_sec(getattr(n, "last_seen", ""))
            cpu_text = self._stale_age_text(seen) if seen is not None else "off"
        stale_sec = getattr(n, "metrics_stale_sec", None)
        if degraded and stale_sec is not None:
            cpu_text = self._stale_age_text(stale_sec)
        if show_metrics:
            return f" {dot} {name:<{self._node_col('name', NODE_COL_WIDTH)}} | {self._node_use_text(n, cpu_text):<{self._node_col('use', NODE_USE_COL_WIDTH)}} {temp_text:<{self._node_col('temp', NODE_TEMP_COL_WIDTH)}} | {self._ram_text(n):<{self._node_col('ram', NODE_RAM_COL_WIDTH)}} | {self._node_disk_text(n):<{self._node_col('disk', NODE_DISK_COL_WIDTH)}} | {self._node_power_text(n):<{self._node_col('power', NODE_POWER_COL_WIDTH)}} | {self._node_ping_text(n):<{self._node_col('ping', NODE_PING_COL_WIDTH)}} | {self._node_conn_text(n):<{self._node_col('conn', NODE_CONN_COL_WIDTH)}}"
        return f" {dot} {name:<{NODE_COL_WIDTH}} {temp_text}"

    def _render_selected_disks(self):
        if not hasattr(self, "disk_rows"):
            return
        node = self._selected_disk_node()
        title = "Disk: --"
        if node is not None:
            title = f"Disk: {self._node_name(node).strip() or node.ip}"
        try:
            self.disk_title_lbl.configure(text=title)
        except tk.TclError:
            pass
        for drive in ("C:", "D:"):
            data = self._disk_for(node, drive) if node is not None else None
            rec = self.disk_rows.get(drive)
            if not rec:
                continue
            rec["data"] = data
            try:
                rec["label"].configure(text=self._disk_text(data), fg=self._disk_text_color(data))
            except tk.TclError:
                pass
            self._redraw_disk_bar(drive)

    def _selected_node(self, fallback=True):
        nodes = getattr(self, "_displayed_nodes", [])
        if not nodes:
            return None
        try:
            sel = self.nodes_list.curselection()
            if sel and 0 <= sel[0] < len(nodes):
                return nodes[sel[0]]
        except tk.TclError:
            pass
        if not fallback:
            return None
        for n in nodes:
            if n.is_this:
                return n
        for n in nodes:
            if n.alive:
                return n
        return nodes[0]

    def _selected_disk_node(self):
        return self._selected_node(fallback=True)

    def _on_node_select(self, _event=None):
        self._render_selected_disks()
        self._update_rdp_button()

    def _rdp_target_node(self):
        node = self._selected_node(fallback=False)
        if node is None or node.is_this:
            return None
        if not getattr(node, "agent", True):
            return None
        if not str(getattr(node, "ip", "") or "").strip():
            return None
        return node

    def _rdp_username_for_node(self, node) -> str:
        user = str(getattr(node, "rdp_user", "") or "").strip()
        if user:
            return user
        ip = str(getattr(node, "ip", "") or "").strip()
        extra = (self.cfg.get("node_overrides") or {}).get(ip)
        return str((extra or {}).get("rdp_user") or "").strip()

    def _rdp_port_for_node(self, node) -> int:
        value = getattr(node, "rdp_port", None)
        ip = str(getattr(node, "ip", "") or "").strip()
        extra = (self.cfg.get("node_overrides") or {}).get(ip)
        if isinstance(extra, dict) and extra.get("rdp_port"):
            value = extra["rdp_port"]
        return normalized_rdp_port(value)

    def _rdp_file_for(self, ip: str, username: str, port=3389) -> str:
        safe = "".join((ch if ch.isalnum() else "_" for ch in ip)) or "node"
        path = os.path.join(config_dir(), f"rdp_{safe}.rdp")
        try:
            use_saved = bool(username and rdp_credential_matches(ip, username))
        except Exception:
            use_saved = False
        lines = [
            "screen mode id:i:2",
            "use multimon:i:0",
            "keyboardhook:i:0",
            "desktopwidth:i:1280",
            "desktopheight:i:720",
            "session bpp:i:32",
            f"full address:s:{rdp_target_address(ip, port)}",
            f"prompt for credentials:i:{(0 if use_saved else 1)}",
            "authentication level:i:2",
            "enablecredsspsupport:i:1",
        ]
        if username:
            lines.append("username:s:" + "".join((ch for ch in username if ch.isprintable())))
        with open(path, "w", encoding="utf-16") as f:
            f.write("\r\n".join(lines) + "\r\n")
        return path

    def _update_rdp_button(self):
        btn = getattr(self, "btn_rdp", None)
        if btn is None:
            return
        try:
            available = bool(self._rdp_target_node()) and (
                not bool(getattr(self, "_rdp_probe_running", False))
            )
            btn.configure(state="normal" if available else "disabled")
        except tk.TclError:
            pass

    def _disk_for(self, node, drive):
        if node is None:
            return None
        target = str(drive or "").upper()[:2]
        for d in getattr(node, "disks", []) or []:
            if not isinstance(d, dict):
                continue
            cur = str(d.get("drive") or "").upper()[:2]
            if cur == target:
                return d
        return None

    def _disk_text(self, data):
        if not data or not data.get("present"):
            return "--"
        used = self._gb_text(data.get("used_gb"))
        total = self._gb_text(data.get("total_gb"))
        pct = self._pct_text(data.get("pct"))
        state = self._disk_activity_text(data)
        temp = _num_or_none(data.get("temperature_c"))
        temp_text = "" if temp is None else f" {int(round(temp))}°C"
        base = f"{used}/{total}G {pct}{temp_text}"
        if not state:
            return base[:24]
        room = 24 - len(base) - 1
        if room >= len(state):
            return f"{base} {state}"
        if data.get("active") and room >= 3:
            return f"{base} run"
        return base[:24]

    def _disk_activity_text(self, data):
        if not data or not data.get("active"):
            return "idle"
        bps = _num_or_none(data.get("io_bps"))
        if bps is None or bps < 1024:
            return "run"
        if bps < 1024**2:
            return f"{int(round(bps / 1024))}K"
        if bps < 100 * 1024**2:
            return f"{bps / 1024 ** 2:.1f}M"
        return f"{int(round(bps / 1024 ** 2))}M"

    def _disk_text_color(self, data):
        if not data or not data.get("present"):
            return GRAY_DK
        pct = _num_or_none(data.get("pct"))
        if pct is None:
            return BLACK
        if pct >= float(self.cfg.get("disk_critical_pct", 95)):
            return RED
        if pct >= float(self.cfg.get("disk_warn_pct", 85)):
            return "#a06000"
        return BLACK

    def _redraw_disk_bar(self, drive):
        rec = getattr(self, "disk_rows", {}).get(drive)
        if not rec:
            return
        canvas = rec.get("canvas")
        data = rec.get("data")
        try:
            canvas.delete("all")
            w = canvas.winfo_width()
            h = canvas.winfo_height()
            if w <= 2 or h <= 2:
                return
            pct = _num_or_none(data.get("pct")) if data else None
            if not data or not data.get("present") or pct is None:
                canvas.create_text(
                    w // 2, h // 2 + 1, text="--", fill=GRAY_DKR, font=self._font_name("small")
                )
                return
            fill_w = max(0, min(w - 2, int((w - 2) * min(100, pct) / 100.0)))
            color = BLUE98
            if pct >= float(self.cfg.get("disk_critical_pct", 95)):
                color = RED
            elif pct >= float(self.cfg.get("disk_warn_pct", 85)):
                color = "#a06000"
            canvas.create_rectangle(1, 1, 1 + fill_w, h - 1, fill=color, outline="")
            if data.get("active"):
                canvas.create_rectangle(max(1, w - 9), 2, w - 3, h - 2, fill=GREEN, outline="")
            canvas.create_text(
                w // 2, h // 2 + 1, text=f"{int(round(pct))}%", fill=GRAY_DKR, font=self._font_name("small")
            )
        except tk.TclError:
            pass

    def _clear_monitor_metric_cache(self):
        if self.monitor:
            try:
                with self.monitor._metrics_lock:
                    self.monitor._metrics_cache.clear()
                    self.monitor._metrics_fail_count.clear()
                    self.monitor._metrics_soft_miss_count.clear()
                    self.monitor._metrics_skip_until.clear()
                    self.monitor._metrics_remote_progress.clear()
            except Exception:
                pass
            try:
                self.monitor.poke()
            except Exception:
                pass

    def _health_snapshot(self) -> dict:
        snapshot = {
            "local_ip": getattr(self, "ip", ""),
            "cpus": getattr(self, "cpus", 0),
            "temp_port": self.cfg.get("temp_port"),
            "node_source": "tailscale",
            "singleton_guard": singleton_guard_state(),
            "ui_heartbeat_age_sec": (
                round(time.monotonic() - self.__dict__["_ui_beat"], 1)
                if "_ui_beat" in self.__dict__
                else None
            ),
            "ui_stall_sec": UI_STALL_SEC,
        }
        startup_sha = str(getattr(self, "_startup_binary_sha", "") or "").strip().upper()
        if re.fullmatch("[A-F0-9]{64}", startup_sha):
            snapshot["sha256"] = startup_sha
            snapshot["sha256_source"] = "startup"
        return snapshot

    def _open_rdp(self):
        node = self._selected_node(fallback=False)
        if node is None:
            self._set_diag(
                "WARN",
                "DIAG WARN RDP target not selected",
                "NEXT Select another PC in the list, then press RDP.",
            )
            return
        name = (
            str(getattr(node, "name", "") or "").strip()
            or str(getattr(node, "hostname", "") or "").strip()
            or str(getattr(node, "ip", "") or "").strip()
            or "node"
        )
        ip = str(getattr(node, "ip", "") or "").strip()
        if node.is_this:
            self._set_diag("WARN", "DIAG WARN RDP target is this PC", "NEXT Select a remote worker node.")
            return
        if not ip:
            self._set_diag("WARN", "DIAG WARN RDP target has no IP", f"NEXT Check Settings for {name}.")
            return
        if self._rdp_probe_running:
            return
        port = self._rdp_port_for_node(node)
        self._rdp_probe_generation += 1
        generation = self._rdp_probe_generation
        snapshot = replace(node, rdp_port=port)
        self._rdp_probe_running = True
        self._update_rdp_button()
        self._set_diag(
            "RUN",
            f"DIAG RUN  checking RDP {name}",
            f"NEXT Testing {rdp_target_address(ip, port)} without blocking the UI.",
        )

        def work():
            try:
                result = probe_remote_access(ip, port, int(self.cfg.get("temp_port") or 8866), timeout=1.2)
            except Exception:
                result = {"rdp": "error", "rcm": "error"}
            self._post(lambda: self._finish_rdp_preflight(generation, snapshot, result))

        threading.Thread(target=work, daemon=True, name="RdpPreflight").start()

    def _finish_rdp_preflight(self, generation: int, node, result: dict):
        if self._closing or generation != self._rdp_probe_generation:
            return
        self._rdp_probe_running = False
        selected = self._selected_node(fallback=False)
        if (
            selected is None
            or str(getattr(selected, "ip", "") or "").strip() != str(getattr(node, "ip", "") or "").strip()
        ):
            self._update_rdp_button()
            self._set_diag(
                "WARN",
                "DIAG WARN RDP target changed",
                "NEXT Select the intended remote node and press RDP again.",
            )
            return
        self._update_rdp_button()
        name = (
            str(getattr(node, "name", "") or "").strip()
            or str(getattr(node, "hostname", "") or "").strip()
            or str(getattr(node, "ip", "") or "").strip()
            or "node"
        )
        ip = str(getattr(node, "ip", "") or "").strip()
        port = self._rdp_port_for_node(node)
        rdp_state = str(result.get("rdp") or "error")
        rcm_state = str(result.get("rcm") or "error")
        self._log(f"rdp preflight: {name} {rdp_target_address(ip, port)} rdp={rdp_state} rcm={rcm_state}")
        if rdp_state == "open":
            self._launch_rdp(node)
            return
        rdp_reason = {
            "refused": "The connection was refused. The target is reachable, but no listener answered on this port.",
            "timeout": "The target did not respond in time. Check the firewall, ACL, network path, and listener.",
            "error": "RCM could not determine the port state.",
        }.get(rdp_state, "RCM could not determine the port state.")
        rcm_line = (
            "RCM 8866 responds, so the target PC itself is online."
            if rcm_state == "open"
            else "RCM health is also unavailable, but RCM and RDP are independent services."
        )
        registered_line = (
            "This device does not run the RCM agent (not a Windows PC).\n"
            if not bool(getattr(node, "agent", True))
            else ""
        )
        message = f"The RDP listener on {name} ({rdp_target_address(ip, port)}) is unreachable.\n\n{rdp_reason}\n{rcm_line}\n\n{registered_line}Possible causes: unsupported or disabled Windows RDP host, TermService, Windows Firewall, Tailscale ACL, or a different RDP port.\n\nOpen Windows Remote Desktop anyway?"
        self._set_diag(
            "WARN",
            f"DIAG WARN RDP listener unreachable: {name}",
            f"NEXT Check Windows RDP host, service, firewall/ACL, and port {port}.",
        )
        if messagebox.askyesno("RDP connection check", message, parent=self):
            self._launch_rdp(node)

    def _launch_rdp(self, node):
        name = (
            str(getattr(node, "name", "") or "").strip()
            or str(getattr(node, "hostname", "") or "").strip()
            or str(getattr(node, "ip", "") or "").strip()
            or "node"
        )
        ip = str(getattr(node, "ip", "") or "").strip()
        port = self._rdp_port_for_node(node)
        try:
            rdp_user = self._rdp_username_for_node(node)
            address = rdp_target_address(ip, port)
            cmd = ["mstsc.exe", f"/v:{address}"]
            next_text = "NEXT Enter Windows credentials in Remote Desktop."
            if rdp_user:
                rdp_file = self._rdp_file_for(ip, rdp_user, port)
                cmd = ["mstsc.exe", rdp_file]
                next_text = f"NEXT Enter password for {rdp_user}."
            self._log(f"rdp: launching {name} at {address}{(' as ' + rdp_user if rdp_user else '')}")
            proc = subprocess.Popen(cmd, creationflags=CREATE_NEW_PROCESS_GROUP)
            self._set_diag("OK", f"DIAG OK   RDP client opened: {name}", next_text)
            self._name_rdp_desktop(name, proc.pid)
        except Exception as exc:
            self._log(f"rdp launch failed: {name} {ip}: {type(exc).__name__}: {exc}")
            self._set_diag(
                "WARN", "DIAG WARN RDP launch failed", f"NEXT {name} {ip}: {type(exc).__name__}: {exc}"
            )

    def _rdp_known_names(self) -> set:
        names = set()
        for node in list(getattr(self, "_displayed_nodes", []) or []):
            for attr in ("name", "hostname", "ip"):
                value = str(getattr(node, attr, "") or "").strip()
                if value:
                    names.add(value)
        return names

    def _name_rdp_desktop(self, name, pid):
        if not self.cfg.get("rdp_name_virtual_desktop", True):
            return
        try:
            if self._rdp_desktop_namer is None:
                self._rdp_desktop_namer = virtual_desktops.RdpDesktopNamer(
                    log=self._log, known_names=self._rdp_known_names
                )
            self._rdp_desktop_namer.track(name, pid)
        except Exception as exc:
            self._log(f"rdp desktop name: not started: {type(exc).__name__}: {exc}")

    def _open_logs(self):
        win = self._logs_win
        try:
            if win is not None and win.winfo_exists():
                win.reload()
                win.lift()
                win.focus_force()
                return
        except Exception:
            pass
        self._logs_win = LogViewerDialog(self, LOG_PATH)

    def _process_cleanup_log(self, text):
        line = str(text or "").replace("\r", " ").replace("\n", " ").strip()
        if not line:
            return
        self._log(line)
        try:
            _append_log_record(PROCESS_CLEANUP_LOG_PATH, time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
        except Exception:
            pass

    def _open_process_cleanup(self):
        win = self._cleanup_win
        try:
            if win is not None and win.winfo_exists():
                win.lift()
                win.focus_force()
                return
        except Exception:
            pass
        if not _HAS_PROCESS_CLEANUP:
            messagebox.showerror(
                "Process Cleanup",
                f"Process cleanup is unavailable in this build.\n\n{_process_cleanup_import_error}",
                parent=self,
            )
            return
        values = self.cfg.get("process_cleanup", {})
        if not isinstance(values, dict):
            values = {}
        try:
            ignored = values.get("ignored_fingerprints", [])
            if not isinstance(ignored, (list, tuple, set, frozenset)):
                ignored = []
            policy = CleanupPolicy(
                sample_sec=max(1.0, min(60.0, float(values.get("sample_sec", 8.0)))),
                grace_sec=max(0.5, min(30.0, float(values.get("grace_sec", 3.0)))),
                result_max_age_sec=max(10.0, min(600.0, float(values.get("result_max_age_sec", 60.0)))),
                ignored_fingerprints=frozenset((str(value) for value in ignored if str(value).strip())),
            )
            self._cleanup_win = ProcessCleanupDialog(self, policy=policy, on_log=self._process_cleanup_log)
        except Exception as exc:
            self._process_cleanup_log(f"Process cleanup UI failed: {type(exc).__name__}")
            messagebox.showerror(
                "Process Cleanup",
                f"Could not open Process Cleanup:\n{type(exc).__name__}: {exc}",
                parent=self,
            )

    def _settings_credential_action(self, action: str, node: dict, parent):
        ip = str(node.get("ip") or "").strip()
        username = str(node.get("rdp_user") or "").strip()
        if node.get("agent") is False:
            messagebox.showinfo(
                "RDP credentials",
                "This device has no RCM agent (not Windows). Select a Windows PC.",
                parent=parent,
            )
            return
        if not ip or not username:
            messagebox.showerror(
                "RDP credentials",
                "Enter a Tailscale IP and RDP account for the selected node first.",
                parent=parent,
            )
            return
        if action == "delete":
            try:
                existed = delete_rdp_credential(ip)
                messagebox.showinfo(
                    "Delete saved credential",
                    "The saved credential was deleted." if existed else "No saved credential was found.",
                    parent=parent,
                )
                refresh = getattr(parent, "_populate_node_tree", None)
                if callable(refresh):
                    refresh()
            except Exception as exc:
                messagebox.showerror(
                    "Delete saved credential",
                    f"Could not delete the credential ({type(exc).__name__}).",
                    parent=parent,
                )
            return

    def _open_settings(self):
        win = self._settings_win
        try:
            if win is not None and win.winfo_exists():
                win.lift()
                win.focus_force()
                return
        except Exception:
            pass
        self._settings_win = SettingsDialog(
            self, self.cfg, self._on_settings_saved, on_credential_action=self._settings_credential_action
        )

    def _on_settings_saved(self, cfg):
        save_config(cfg, raise_on_error=True)
        self.cfg = cfg
        self.ip = resolve_local_ip(cfg)
        self._refresh_identity_label()
        self.apply_login_autostart(cfg.get("autostart_login", False))
        self._apply_ui_scaling_from_config()
        self._apply_diag_font()
        self.update_idletasks()
        self._fit_to_content(persist=False)
        self._sync_metrics_runtime()
        if _HAS_TRAY:
            self._rebuild_tray()
        self._start_inventory()
        self._start_monitor()
        return True

    def apply_login_autostart(self, enabled):
        if not _IS_WIN:
            return
        if _skip_uac_for_tests():
            self._log("autostart: skipped (test launch)")
            return

        def work():
            try:
                self._log("autostart: " + set_login_autostart(bool(enabled)))
            except Exception as exc:
                self._log(f"autostart error: {type(exc).__name__}: {exc}")

        threading.Thread(target=work, daemon=True, name="LoginAutostart").start()

    def _build_tray(self):
        if not _HAS_TRAY:
            self.tray = None
            return False
        try:
            img = Image.open(resource_path("assets/icon.png"))
        except Exception:
            img = Image.new("RGB", (64, 64), (192, 192, 192))
        menu_items = [
            pystray.MenuItem("Show", lambda *a: self._post(self._show_window), default=True),
            pystray.MenuItem("Process Cleanup", lambda *a: self._post(self._open_process_cleanup)),
            pystray.MenuItem("Logs", lambda *a: self._post(self._open_logs)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda *a: self._post(lambda: self._quit(source="tray"))),
        ]
        menu = pystray.Menu(*menu_items)
        icon = pystray.Icon("RayClusterManager", img, APP_NAME, menu)
        self.tray = icon

        def _run_tray():
            try:
                icon.run()
            except Exception as exc:
                if self.tray is icon:
                    self.tray = None
                try:
                    self._post(lambda exc=exc: self._log(f"tray icon error: {exc}"))
                except Exception:
                    pass
            finally:
                if self.tray is icon and (not self._closing):
                    self.tray = None

        threading.Thread(target=_run_tray, daemon=True, name="TrayIcon").start()
        return True

    def _rebuild_tray(self):
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
            self.tray = None
        return self._build_tray()

    def _ensure_tray(self):
        if self.tray:
            return True
        try:
            return bool(self._build_tray())
        except Exception as exc:
            self.tray = None
            self._log(f"tray build failed: {exc}")
            return False

    def _refresh_tray_title(self, text):
        self._tray_fleet_text = text
        if self.tray:
            title = f"{APP_NAME}\n{text}"
            try:
                self.tray.title = title[:127]
            except Exception:
                pass

    def _show_window(self):
        try:
            self.deiconify()
            self.lift()
            self.focus_force()
        except tk.TclError:
            pass

    def _on_close_button(self):
        self.cfg["on_close"] = "tray"
        if self._ensure_tray():
            self.withdraw()
            self._log("minimized to tray (agent still serving)")
        else:
            self._show_window()
            if messagebox.askyesno(
                "Quit RCM", "The notification area icon is not available. Quit RCM?", parent=self
            ):
                self._quit(source="window")

    def _quit(self, source="window"):
        if self._closing:
            return
        self._closing = True
        self._log(f"quit requested from {source} - cleaning up...")
        _schedule_frozen_temp_cleanup(self._log)
        cleanup_win = self._cleanup_win
        try:
            if cleanup_win is not None and cleanup_win.winfo_exists():
                cleanup_win.cancel_and_close()
        except Exception:
            pass
        try:
            self.withdraw()
        except Exception:
            pass
        tray = self.tray
        self.tray = None
        if tray:
            try:
                tray.stop()
                self._log("tray icon stopped")
            except Exception as exc:
                self._log(f"  cleanup tray: {exc}")
        for job_name in (
            "_diag_tick_job",
            "_ui_scaling_guard_job",
            "_duplicate_guard_job",
            "_metrics_retry_job",
        ):
            job = getattr(self, job_name, None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
                try:
                    setattr(self, job_name, None)
                except Exception:
                    pass

        def _hard_kill():
            time.sleep(8.0)
            try:
                self._log("quit hard-exit timeout reached")
            except Exception:
                pass
            _terminate_now(0)

        threading.Thread(target=_hard_kill, daemon=True).start()

        def _safe(fn, label):
            try:
                fn()
            except Exception as exc:
                try:
                    self._log(f"  cleanup {label}: {exc}")
                except Exception:
                    pass

        def _finish_normal_exit():
            try:
                self.quit()
            except Exception:
                pass
            try:
                self.destroy()
            except Exception:
                pass

        quit_done = threading.Event()
        self._quit_done = quit_done

        def _watch_quit_done():
            if quit_done.is_set():
                _finish_normal_exit()
                return
            try:
                self.after(100, _watch_quit_done)
            except Exception:
                pass

        try:
            self.after(100, _watch_quit_done)
        except Exception:
            pass

        def _cleanup_and_exit():
            if self.inventory:
                _safe(self.inventory.stop, "tailscale inventory")
            if self.apps_monitor:
                _safe(self.apps_monitor.stop, "setup checks")
            if self.monitor:
                _safe(self.monitor.stop, "monitor")
                try:
                    self.monitor.join(timeout=2.0)
                except Exception:
                    pass
            if self._temp_srv:
                _safe(self._temp_srv.stop, "temp_srv")
                try:
                    self._temp_srv.join(timeout=2.0)
                except Exception:
                    pass
            if _HAS_SENSOR:
                _safe(sensor_poller.stop_background_poll, "sensor_poller")
            self._log("quit cleanup complete")
            quit_done.set()
            time.sleep(3.0)
            _terminate_now(0)

        threading.Thread(target=_cleanup_and_exit, daemon=True, name="QuitCleanup").start()


class _SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


_GUARD_SDDL = "D:(A;;GA;;;WD)S:(ML;;NW;;;LW)"
ERROR_ACCESS_DENIED = 5
ERROR_ALREADY_EXISTS = 183


def _kernel32():
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _close_handle(handle) -> None:
    if not handle:
        return
    try:
        k32 = _kernel32()
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.CloseHandle(handle)
    except Exception:
        pass


def _guard_security_attributes():
    try:
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
        convert.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.ULONG),
        ]
        convert.restype = wintypes.BOOL
        descriptor = ctypes.c_void_p()
        size = wintypes.ULONG(0)
        if not convert(_GUARD_SDDL, 1, ctypes.byref(descriptor), ctypes.byref(size)):
            return None
        attrs = _SECURITY_ATTRIBUTES()
        attrs.nLength = ctypes.sizeof(_SECURITY_ATTRIBUTES)
        attrs.lpSecurityDescriptor = descriptor
        attrs.bInheritHandle = False
        return attrs
    except Exception:
        return None


def _create_named_mutex(name: str):
    k32 = _kernel32()
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k32.CreateMutexW.restype = wintypes.HANDLE
    attrs = _guard_security_attributes()
    pointer = ctypes.byref(attrs) if attrs is not None else None
    k32.SetLastError(0)
    handle = k32.CreateMutexW(pointer, False, name)
    err = ctypes.get_last_error()
    if not handle and err != ERROR_ACCESS_DENIED and name.startswith("Global\\"):
        k32.SetLastError(0)
        handle = k32.CreateMutexW(pointer, False, name.replace("Global\\", "Local\\", 1))
        err = ctypes.get_last_error()
    return (handle or None, err)


def _acquire_single_instance() -> bool:
    global _mutex_handle, _singleton_guard_state
    if _test_bypass_singleton():
        _singleton_guard_state = "bypassed"
        return True
    if not _IS_WIN:
        _singleton_guard_state = "not_windows"
        return True
    try:
        handle, err = _create_named_mutex(SINGLETON_MUTEX_NAME)
        if handle is None:
            if err == ERROR_ACCESS_DENIED:
                _singleton_guard_state = "held_by_other"
                return False
            _singleton_guard_state = f"failed_open:CreateMutexW err={err}"
            return True
        if err == ERROR_ALREADY_EXISTS:
            _close_handle(handle)
            _mutex_handle = None
            _singleton_guard_state = "held_by_other"
            return False
        _mutex_handle = handle
        _singleton_guard_state = "owned"
        return True
    except Exception as exc:
        _singleton_guard_state = f"failed_open:{type(exc).__name__}"
        return True


def _release_single_instance():
    global _mutex_handle
    handle, _mutex_handle = (_mutex_handle, None)
    if not _IS_WIN:
        return
    _close_handle(handle)


def _singleton_is_held() -> bool:
    if not _IS_WIN:
        return False
    SYNCHRONIZE = 1048576
    try:
        k32 = _kernel32()
        k32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        k32.OpenMutexW.restype = wintypes.HANDLE
        for name in (SINGLETON_MUTEX_NAME, SINGLETON_MUTEX_NAME.replace("Global\\", "Local\\", 1)):
            k32.SetLastError(0)
            handle = k32.OpenMutexW(SYNCHRONIZE, False, name)
            err = ctypes.get_last_error()
            if handle:
                _close_handle(handle)
                return True
            if err == ERROR_ACCESS_DENIED:
                return True
        return False
    except Exception:
        return False


def _acquire_startup_gate(timeout_sec: float = 30.0) -> bool:
    global _startup_gate_handle
    if not _IS_WIN or _test_bypass_singleton():
        return True
    try:
        handle, _err = _create_named_mutex(STARTUP_GATE_MUTEX_NAME)
        if handle is None:
            return True
        k32 = _kernel32()
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        result = k32.WaitForSingleObject(handle, int(max(0.0, timeout_sec) * 1000))
        if result in (0, 128):
            _startup_gate_handle = handle
            return True
        _close_handle(handle)
        return False
    except Exception:
        return True


def _release_startup_gate():
    global _startup_gate_handle
    handle, _startup_gate_handle = (_startup_gate_handle, None)
    if not _IS_WIN or not handle:
        return
    try:
        k32 = _kernel32()
        k32.ReleaseMutex.argtypes = [wintypes.HANDLE]
        k32.ReleaseMutex.restype = wintypes.BOOL
        k32.ReleaseMutex(handle)
    except Exception:
        pass
    _close_handle(handle)


def _wait_for_elevated_child(timeout_sec: float = ELEVATION_HANDOFF_WAIT_SEC):
    deadline = time.monotonic() + max(0.0, timeout_sec)
    while time.monotonic() < deadline:
        if _singleton_is_held():
            return True
        time.sleep(0.25)
    return False


def _process_age_sec(pid: int):
    if not _IS_WIN:
        return None
    PROCESS_QUERY_LIMITED_INFORMATION = 4096
    handle = None
    try:
        k32 = _kernel32()
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return None
        filetime_ptr = ctypes.POINTER(wintypes.FILETIME)
        k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [filetime_ptr] * 4
        k32.GetProcessTimes.restype = wintypes.BOOL
        created = wintypes.FILETIME()
        exited = wintypes.FILETIME()
        kernel_time = wintypes.FILETIME()
        user_time = wintypes.FILETIME()
        if not k32.GetProcessTimes(
            handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        ):
            return None
        k32.GetSystemTimeAsFileTime.argtypes = [filetime_ptr]
        now = wintypes.FILETIME()
        k32.GetSystemTimeAsFileTime(ctypes.byref(now))

        def _ticks(value) -> int:
            return int(value.dwHighDateTime) << 32 | int(value.dwLowDateTime)

        return max(0.0, (_ticks(now) - _ticks(created)) / 10000000.0)
    except Exception:
        return None
    finally:
        _close_handle(handle)


def _is_still_starting(pid: int) -> bool:
    age = _process_age_sec(pid)
    return age is not None and age < SAME_BUILD_MIN_AGE_SEC


def _local_rcm_health_ports() -> list[int]:
    ports = [8866]
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
        port = int((raw or {}).get("temp_port") or 0)
        if 0 < port <= 65535 and port not in ports:
            ports.insert(0, port)
    except Exception:
        pass
    return ports


def _local_rcm_health(timeout: float = 1.5) -> tuple[Optional[dict], str]:
    errors: list[str] = []
    for port in _local_rcm_health_ports():
        try:
            res = requests.get(f"http://127.0.0.1:{port}/health", timeout=timeout)
            if not res.ok:
                errors.append(f":{port} HTTP {res.status_code}")
                continue
            data = res.json()
            if isinstance(data, dict):
                data.setdefault("_health_port", port)
                return (data, "")
            errors.append(f":{port} invalid JSON")
        except Exception as exc:
            errors.append(f":{port} {type(exc).__name__}: {exc}")
    return (None, "; ".join(errors) if errors else "no health ports")


def _local_health_server_expected() -> bool:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            temp_on = bool(raw.get("temp_enabled", DEFAULT_CONFIG["temp_enabled"]))
            metrics_on = bool(raw.get("metrics_enabled", DEFAULT_CONFIG["metrics_enabled"]))
            return temp_on or metrics_on
    except Exception:
        pass
    return True


def _wait_for_local_rcm_health(grace_sec: float = 6.0, timeout: float = 0.6) -> tuple[Optional[dict], str]:
    deadline = time.monotonic() + max(0.0, grace_sec)
    last_err = ""
    while time.monotonic() < deadline:
        health, err = _local_rcm_health(timeout=timeout)
        if health is not None:
            return (health, "")
        last_err = err
        time.sleep(0.3)
    return (None, last_err)


def _try_replace_stale_rcm_instance() -> tuple[bool, str, bool]:
    if not (_IS_WIN and getattr(sys, "frozen", False)):
        return (False, "not a frozen Windows startup", False)
    health, err = _local_rcm_health()
    if health is None:
        targets, same, unknown, details = _replacement_targets_from_processes()
        if targets is None:
            return (False, f"existing RCM did not answer /health ({err}); {details}", False)
        if targets:
            ok, msg = _cleanup_duplicate_rcm_processes(wait_sec=8.0, target_pids=targets)
            if ok:
                return (True, "replaced non-responsive older/different RCM: " + msg, False)
            if not _is_admin():
                return (False, "non-responsive older/different RCM owns the singleton; " + msg, True)
            return (False, msg, False)
        if unknown:
            unknown_pids = [pid for pid, _reason in unknown]
            if not _is_admin():
                return (
                    False,
                    f"existing RCM did not answer /health ({err}); process identity needs admin: {details}",
                    True,
                )
            ok, msg = _cleanup_duplicate_rcm_processes(wait_sec=8.0, target_pids=unknown_pids)
            if ok:
                return (True, "replaced non-responsive RCM with unreadable identity: " + msg, False)
            return (False, msg, False)
        if same:
            if not _local_health_server_expected():
                return (
                    False,
                    f"current build is already running and local /health is disabled by config; {details}",
                    False,
                )
            later_health, later_err = _wait_for_local_rcm_health()
            if later_health is not None:
                later_version = str(later_health.get("version") or "")
                later_tag = str(later_health.get("build_tag") or "")
                later_sha = str(later_health.get("sha256") or "").upper()
                if (
                    later_version == APP_VERSION
                    and later_tag == APP_BUILD_TAG
                    and _is_real_sha(later_sha)
                    and (later_sha == file_sha256(current_binary_path()))
                ):
                    return (False, "current build is already running", False)
            starting = [pid for pid in same if _is_still_starting(pid)]
            if starting:
                return (
                    False,
                    "current build is still starting (pid "
                    + ", ".join((str(pid) for pid in starting))
                    + "); not replacing it",
                    False,
                )
            ok, msg = _cleanup_duplicate_rcm_processes(wait_sec=8.0, target_pids=same)
            if ok:
                return (
                    True,
                    f"replaced non-responsive current-build RCM after health grace ({later_err or err}): {msg}",
                    False,
                )
            if not _is_admin():
                return (False, "non-responsive current-build RCM owns the singleton; " + msg, True)
            return (False, msg, False)
        return (False, f"existing RCM did not answer /health ({err})", False)
    version = str(health.get("version") or "")
    tag = str(health.get("build_tag") or "")
    sha = str(health.get("sha256") or "").upper()
    current_sha = file_sha256(current_binary_path())
    same_build = (
        version == APP_VERSION and tag == APP_BUILD_TAG and _is_real_sha(sha) and (sha == current_sha)
    )
    if same_build:
        return (False, "current build is already running", False)
    label = f"{version or '?'} {tag or '?'}".strip()
    target_pids = None
    try:
        health_pid = int(health.get("pid") or 0)
        if health_pid and health_pid != os.getpid():
            target_pids = [health_pid]
    except Exception:
        target_pids = None
    ok, msg = _cleanup_duplicate_rcm_processes(wait_sec=8.0, target_pids=target_pids)
    if ok:
        return (True, f"replaced older RCM {label}: {msg}", False)
    if not _is_admin():
        return (False, f"older RCM {label} owns the singleton; {msg}", True)
    else:
        return (False, msg, False)


def _show_existing_instance_window() -> bool:
    if not _IS_WIN:
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        matches = []
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def visit(hwnd, _lparam):
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if buf.value.startswith(APP_NAME):
                matches.append(hwnd)
                return False
            return True

        user32.EnumWindows(enum_proc(visit), 0)
        if not matches:
            return False
        hwnd = matches[0]
        user32.ShowWindow(hwnd, 9)
        user32.ShowWindow(hwnd, 5)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def _notify_existing_instance(reason: str = ""):
    if not _IS_WIN:
        return
    try:
        msg = "Ray Cluster Manager is already running.\n\nUse the existing tray/window, or quit it first before launching the updated build."
        if reason:
            msg += f"\n\n{reason}"
        ctypes.windll.user32.MessageBoxW(None, msg, APP_NAME, 64)
    except Exception:
        pass


def _is_admin() -> bool:
    if not _IS_WIN:
        return True
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def _try_elevate() -> bool:
    if not _IS_WIN:
        return False
    try:
        passthrough = [a for a in sys.argv[1:] if a != ELEVATED_CHILD_FLAG]
        args = " ".join((f'"{a}"' for a in passthrough + [ELEVATED_CHILD_FLAG]))
        if getattr(sys, "frozen", False):
            target = sys.executable
            arg_str = args
        else:
            target = sys.executable
            arg_str = f'"{os.path.abspath(sys.argv[0])}" {args}'.strip()
        rv = ctypes.windll.shell32.ShellExecuteW(None, "runas", target, arg_str, None, 1)
        return rv > 32
    except Exception:
        return False


def _terminate_now(code: int = 0) -> None:
    if _IS_WIN:
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
            kernel32.TerminateProcess(wintypes.HANDLE(-1), int(code))
        except Exception:
            pass
    os._exit(code)


def _skip_uac_for_tests() -> bool:
    return os.environ.get("RCM_SKIP_UAC_FOR_TESTS") == "1"


def _test_bypass_singleton() -> bool:
    return _skip_uac_for_tests() and os.environ.get("RCM_TEST_BYPASS_SINGLETON") == "1"


def _test_disable_duplicate_guard() -> bool:
    return _skip_uac_for_tests() and os.environ.get("RCM_TEST_DISABLE_DUPLICATE_GUARD") == "1"


def _test_disable_watchdog() -> bool:
    return _skip_uac_for_tests() and os.environ.get("RCM_TEST_DISABLE_WATCHDOG") == "1"


def _is_elevated_child() -> bool:
    return ELEVATED_CHILD_FLAG in sys.argv[1:]


def main():
    if getattr(sys, "frozen", False):
        os.chdir(app_dir())
    handed_off = _is_elevated_child()
    if not handed_off and (not _acquire_startup_gate()):
        _show_existing_instance_window()
        _notify_existing_instance("Another launch is already starting up.")
        raise SystemExit(0)
    try:
        if not _acquire_single_instance():
            replaced, msg, needs_admin = _try_replace_stale_rcm_instance()
            if needs_admin:
                if _try_elevate():
                    _wait_for_elevated_child()
                    raise SystemExit(0)
                _show_existing_instance_window()
                _notify_existing_instance(msg + "\n\nRun the current build as administrator to replace it.")
                raise SystemExit(0)
            if replaced and _acquire_single_instance():
                os.environ["RCM_STARTUP_DUP_CLEANUP"] = msg
            else:
                _show_existing_instance_window()
                _notify_existing_instance(msg if msg else "")
                raise SystemExit(0)
        if _IS_WIN and (not _is_admin()) and (not _skip_uac_for_tests()) and (not handed_off):
            _release_single_instance()
            if _try_elevate():
                _wait_for_elevated_child()
                raise SystemExit(0)
            if not _acquire_single_instance():
                _show_existing_instance_window()
                _notify_existing_instance()
                raise SystemExit(0)
            os.environ["RCM_NON_ADMIN"] = "1"
        elif _IS_WIN and handed_off and (not _is_admin()):
            os.environ["RCM_NON_ADMIN"] = "1"
    finally:
        _release_startup_gate()
    if _IS_WIN and getattr(sys, "frozen", False) and (not _test_disable_duplicate_guard()):
        ok, msg = _cleanup_duplicate_rcm_processes()
        if msg and msg != "no duplicate RCM processes":
            os.environ["RCM_STARTUP_DUP_CLEANUP"] = msg
        if not ok:
            _notify_existing_instance(
                f"Could not close the older background process.\n\n{msg}\n\nRun the current build as administrator or close the old RCM from Task Manager."
            )
            raise SystemExit(0)
    app = RayApp()
    app.mainloop()
    if getattr(app, "_closing", False):
        app._log("process exit")
        _terminate_now(0)


if __name__ == "__main__":
    main()

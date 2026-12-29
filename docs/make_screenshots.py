"""Draws docs/images/*.png from a made-up fleet.  Nothing of the PC it runs on is shown.

    .venv\\Scripts\\python.exe docs\\make_screenshots.py

Every PC name, address and reading comes from FLEET below.  Tailscale is not asked,
no agent is started, and settings go to a temporary folder.
"""

import ctypes
import os
import re
import shutil
import sys
import tempfile
import time
import tkinter as tk
from ctypes import wintypes
from pathlib import Path
from tkinter import ttk
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
PROFILE = tempfile.mkdtemp(prefix="rcm-shots-")
os.environ.update(
    APPDATA=PROFILE,
    LOCALAPPDATA=PROFILE,
    RCM_SKIP_UAC_FOR_TESTS="1",
    RCM_TEST_BYPASS_SINGLETON="1",
    RCM_TEST_DISABLE_DUPLICATE_GUARD="1",
    RCM_TEST_DISABLE_WATCHDOG="1",
)
sys.path.insert(0, str(HERE.parent / "src"))

import socket  # noqa: E402

REAL = [socket.gethostname(), os.environ.get("USERNAME", ""), os.environ.get("COMPUTERNAME", "")]
socket.gethostname = lambda: "DESK-PC"

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

import process_cleanup as pc  # noqa: E402
import process_cleanup_ui as pcui  # noqa: E402
import ray_monitor as rm  # noqa: E402
import setup_apps  # noqa: E402

GB = 1024**3
FLEET = [
    # name, address, os, online, CPU %, CPU C, GPU C, CPU W, GPU W, GPU %, RAM used, RAM GB, C: %, SSD C, ping, network
    ("DESK-PC", "100.64.0.1", "windows", True, 23, 54, 47, 48, 62, 31, 19.8, 32, 58, 41, 9, "Eth:Office"),
    (
        "RENDER-PC",
        "100.64.0.2",
        "windows",
        True,
        91,
        78,
        71,
        142,
        263,
        97,
        51.2,
        64,
        71,
        49,
        11,
        "Eth:Office",
    ),
    ("LAPTOP", "100.64.0.3", "windows", True, 12, 49, None, 9, None, 4, 7.4, 16, 44, 38, 14, "Wi:Home-5G"),
    ("MEDIA-PC", "100.64.0.4", "windows", True, 6, 43, None, 7, None, 2, 5.1, 16, 63, 36, 12, "Eth:Home"),
    ("OLD-LAPTOP", "100.64.0.5", "windows", False) + (None,) * 10 + ("",),
    ("NAS-BOX", "100.64.0.6", "linux", True) + (None,) * 10 + ("",),
]
NODES = [
    {
        "ip": row[1],
        "ts_name": row[0],
        "hostname": row[0],
        "os": row[2],
        "online": row[3],
        "agent": row[2] == "windows",
        "is_self": row[0] == "DESK-PC",
        "last_seen": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3 * 3600)),
    }
    for row in FLEET
]


def fake_metrics(self, nodes):
    rows = {row[1]: row for row in FLEET}
    for n in nodes:
        r = rows[n.ip]
        if not r[3]:
            continue
        _, _, _, _, n.os_cpu_pct, n.temp_cpu_pkg, n.temp_gpu, n.cpu_power_w, n.gpu_power_w, n.gpu_load_pct = (
            r[:10]
        )
        n.temp_cpu_max, n.ram_used_gb, n.ram_total_gb, n.ping_ms, n.conn_label = (
            r[5],
            r[10],
            r[11],
            r[14],
            r[15],
        )
        n.ram_pct, n.ram_available_gb = r[10] / r[11] * 100, r[11] - r[10]
        n.disks = [
            {
                "drive": "C:",
                "present": True,
                "pct": r[12],
                "used_gb": r[12] * 10.0,
                "total_gb": 1000.0,
                "free_gb": 1000.0 - r[12] * 10,
                "temperature_c": r[13],
            }
        ]
        n.net_down_bps, n.net_up_bps = 1.8e6, 2.4e5
        n.net_down_total_bytes, n.net_up_total_bytes, n.metrics_uptime_sec = 9.0 * GB, 1.4 * GB, 93600.0
        n.metrics_ts, n.metrics_age_sec, n.metrics_error, n.temp_error = time.time(), 0.4, "", ""


def fake_setup(nodes, local, _gather):
    labels = [
        ("rcm-autostart", "RCM autostart"),
        ("pawnio", "PawnIO (CPU temp)"),
        ("git", "Git"),
        ("7zip", "7-Zip"),
        ("reboot-pending", "No restart pending"),
    ]
    missing = {("LAPTOP", "pawnio"), ("LAPTOP", "7zip"), ("MEDIA-PC", "git")}
    rows = []
    for node in nodes:
        name = node.get("name") or node.get("ts_name")
        row = {k: node.get(k) for k in ("ip", "os", "online", "agent")}
        row.update(name=name, hostname=name, is_self=name == "DESK-PC", data=None)
        row["state"] = "no-agent" if not node.get("agent") else "ok" if node.get("online") else "offline"
        if row["state"] == "ok":
            row["data"] = {
                "ok": True,
                "host": name,
                "ts": time.time(),
                "apps": [
                    {
                        "id": i,
                        "label": text,
                        "state": "missing" if (name, i) in missing else "ok",
                        "detail": "",
                        "installable": i != "reboot-pending",
                    }
                    for i, text in labels
                ],
            }
        rows.append(row)
    return {
        "ok": True,
        "host": "DESK-PC",
        "ts": time.time(),
        "columns": [{"id": i, "label": text} for i, text in labels],
        "rows": rows,
    }


def candidate(pid, label, kind, score, reasons, cpu, mb, hours, command):
    who = pc.ProcessIdentity(pid, time.time() - hours * 3600, "C:\\Tools\\node.exe", f"demo-{pid}")
    return pc.CleanupCandidate(
        f"group-{pid}", who, (who,), (pid,), label, kind, score, reasons, cpu, mb * 1024**2, hours * 3600,
        project_root="C:\\Projects\\demo", safe_command=command, scanned_monotonic=time.monotonic(),
    )  # fmt: skip


def fake_scan(*_args, **_kwargs):
    now = time.time()
    items = [
        candidate(8420, "Dev server (node)", pc.CLASS_RECOMMENDED, 90,
                  ("Its parent process is gone", "No active connection"), 6.2, 812, 26, "node vite dev"),
        candidate(9136, "Test runner (python)", pc.CLASS_REVIEW, 55,
                  ("Running for a long time",), 0.4, 240, 9, "python -m pytest --watch"),
        candidate(5012, "Python service", pc.CLASS_PROTECTED, 10,
                  ("Has an active connection",), 0.1, 96, 51, "python app.py"),
    ]  # fmt: skip
    return pc.ScanResult(items, 214, 8.0, now - 8, now)


TICKER = "TECH NOTE :: 1 GB/s for one hour moves 3.6 TB. The notebook still says it is busy."


def ticker_at_start(app) -> None:
    """Waits until the moving line stands at the left edge, so no word is cut in half."""
    end = time.monotonic() + 60
    while time.monotonic() < end:
        app.update()
        for widget in walk(app):
            if isinstance(widget, tk.Canvas):
                for item in widget.find_all():
                    if widget.type(item) == "text" and widget.itemcget(item, "text").startswith(TICKER[:9]):
                        box = widget.bbox(item)
                        if box and 0 <= box[0] <= 12:
                            return
        time.sleep(0.01)
    raise SystemExit("The moving line was never at the left edge.")


def walk(widget):
    yield widget
    for child in widget.winfo_children():
        yield from walk(child)


# Numbers on main-guide.png as (x, y) shares of the window.  The README explains them.
MARKS = [
    (0.085, 0.178), (0.958, 0.418), (0.178, 0.519), (0.227, 0.519), (0.287, 0.519), (0.384, 0.519),
    (0.510, 0.519), (0.654, 0.519), (0.750, 0.519), (0.822, 0.519), (0.953, 0.519), (0.146, 0.965),
]  # fmt: skip


def number(source: str, target: str) -> None:
    big = 4
    image = Image.open(HERE / "images" / source).convert("RGB")
    layer = image.resize((image.width * big, image.height * big), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(layer)
    radius = round(image.width * 0.0125) * big
    font = ImageFont.truetype("segoeuib.ttf", round(radius * 1.25))
    for n, (x, y) in enumerate(MARKS, 1):
        cx, cy = x * layer.width, y * layer.height
        ring = (cx - radius, cy - radius, cx + radius, cy + radius)
        draw.ellipse(ring, fill="#d1242f", outline="white", width=2 * big)
        draw.text((cx, cy), str(n), fill="white", font=font, anchor="mm")
    layer.resize(image.size, Image.Resampling.LANCZOS).save(HERE / "images" / target, optimize=True)
    print(target, image.size)


def texts(widget):
    """Every text a window shows."""
    for option in ("text", "title"):
        try:
            yield str(widget.cget(option))
        except Exception:
            pass
    if isinstance(widget, tk.Entry):
        yield widget.get()
    if isinstance(widget, tk.Text):
        yield widget.get("1.0", "end")
    if isinstance(widget, tk.Canvas):
        for item in widget.find_all():
            if widget.type(item) == "text":
                yield widget.itemcget(item, "text")
    if isinstance(widget, ttk.Treeview):
        for row in widget.get_children():
            yield " ".join(map(str, widget.item(row, "values")))
    for child in widget.winfo_children():
        if not isinstance(child, tk.Toplevel):
            yield from texts(child)


def refuse_real_values(window) -> None:
    shown = "\n".join([window.title(), *texts(window)])
    known = {row[1] for row in FLEET} | {"127.0.0.1"}
    found = [ip for ip in re.findall(r"\b\d+\.\d+\.\d+\.\d+\b", shown) if ip not in known]
    found += [word for word in REAL if len(word) > 2 and word.lower() in shown.lower()]
    if found:
        raise SystemExit(f"Not taken: the window shows real values of this PC ({len(found)}).")


def grab(window, name: str) -> None:
    """The window's own pixels (PrintWindow), so nothing behind it can get into the picture."""
    window.update()
    refuse_real_values(window)
    user, gdi = ctypes.windll.user32, ctypes.windll.gdi32
    user.GetAncestor.restype = user.GetWindowDC.restype = wintypes.HANDLE
    gdi.CreateCompatibleDC.restype = gdi.CreateCompatibleBitmap.restype = wintypes.HANDLE
    hwnd = wintypes.HWND(user.GetAncestor(wintypes.HWND(window.winfo_id()), 2))
    box = wintypes.RECT()
    user.GetWindowRect(hwnd, ctypes.byref(box))
    w, h = box.right - box.left, box.bottom - box.top
    screen = wintypes.HANDLE(user.GetWindowDC(hwnd))
    memory = wintypes.HANDLE(gdi.CreateCompatibleDC(screen))
    bitmap = wintypes.HANDLE(gdi.CreateCompatibleBitmap(screen, w, h))
    gdi.SelectObject(memory, bitmap)
    user.PrintWindow(hwnd, memory, 2)
    header = (ctypes.c_uint32 * 10)(40, w, 2**32 - h, 1 | 32 << 16)
    pixels = ctypes.create_string_buffer(w * h * 4)
    gdi.GetDIBits(memory, bitmap, 0, h, pixels, header, 0)
    gdi.DeleteObject(bitmap)
    gdi.DeleteDC(memory)
    user.ReleaseDC(hwnd, screen)
    image = Image.frombuffer("RGB", (w, h), pixels, "raw", "BGRX", 0, 1)
    seen = wintypes.RECT()  # without the invisible border Windows adds for resizing
    if not ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(seen), ctypes.sizeof(seen)):
        image = image.crop(
            (seen.left - box.left, seen.top - box.top, seen.right - box.left, seen.bottom - box.top)
        )
    image.save(HERE / "images" / name, optimize=True)
    print(name, image.size)


def wait(app, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.update()
        time.sleep(0.02)


def main() -> int:
    (HERE / "images").mkdir(exist_ok=True)
    rm._HAS_TRAY = False
    rm.resolve_local_ip = lambda cfg: "100.64.0.1"
    rm.logical_cpus = lambda: 16
    rm._tcp_open = lambda *_: True
    rm._process_count = lambda *_: 1
    rm.FleetMonitor._enrich_metrics = fake_metrics
    rm.RayApp._start_inventory = lambda self: self.cfg.update(
        _runtime_tailnet=NODES,
        node_overrides={row[1]: {"rdp_user": "demo"} for row in FLEET[1:5]},
    )
    rm.RayApp._start_apps_monitor = lambda self: None
    rm.RayApp._start_agent_watch = lambda self: None
    rm.RayApp._sync_metrics_runtime = lambda self: None
    rm.sensor_poller.get_poller = lambda: SimpleNamespace(
        open=lambda: "not used for pictures", read=lambda: None, close=lambda: None
    )
    setup_apps.fleet_payload = fake_setup
    pcui.scan_processes = fake_scan
    rm.RayApp._next_board_line = lambda self: TICKER
    app = rm.RayApp()
    try:
        app.geometry("+80+60")
        wait(app, 8)
        names = app.nodes_list.get(0, "end")
        app.nodes_list.selection_set(next(i for i, line in enumerate(names) if "LAPTOP" in line))
        app._on_node_select()
        ticker_at_start(app)
        grab(app, "main.png")
        number("main.png", "main-guide.png")
        app._show_main_tab("setup")
        app._refresh_setup()
        wait(app, 3)
        grab(app, "setup.png")
        app._show_main_tab("nodes")
        app._open_settings()
        dialog = next(w for w in app.winfo_children() if isinstance(w, rm.SettingsDialog))
        wait(app, 1)
        dialog.geometry(f"{int(dialog.winfo_width() * 1.12)}x{int(dialog.winfo_height() * 1.12)}")
        for section, name in ((3, "settings-nodes.png"), (2, "settings-monitoring.png")):
            dialog._show_settings_section(section)
            wait(app, 1)
            grab(dialog, name)
        dialog._show_settings_section(5)
        for language, name in (
            ("English", "help-en.png"),
            ("한국어", "help-ko.png"),
            ("日本語", "help-ja.png"),
            ("Español", "help-es.png"),
            ("中文", "help-zh.png"),
        ):
            dialog.var_help_language.set(language)
            dialog._refresh_help_text()
            wait(app, 1)
            grab(dialog, name)
        dialog.destroy()
        app._open_process_cleanup()
        wait(app, 2)
        cleanup = next(w for w in app.winfo_children() if isinstance(w, pcui.ProcessCleanupDialog))
        cleanup._set_details_expanded(True)
        wait(app, 1)
        grab(cleanup, "cleanup.png")
    finally:
        app._quit(source="screenshots")
        shutil.rmtree(PROFILE, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

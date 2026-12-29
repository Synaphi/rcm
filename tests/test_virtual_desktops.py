from __future__ import annotations
import _path  # noqa: F401
import ctypes
import os
import sys
import time
import unittest
from ctypes import wintypes
import virtual_desktops as vd

D1 = "{11111111-1111-1111-1111-111111111111}"
D2 = "{22222222-2222-2222-2222-222222222222}"


class FakeShell:

    def __init__(self, names=None):
        self.names = dict(names or {D1: "", D2: ""})
        self.windows = {}
        self.window_desk = {}
        self.alive = set()
        self.writes = []
        self.fail_set = False

    def backend(self):
        return {
            "list_desktops": lambda: [
                {"id": k, "name": v, "index": i} for i, (k, v) in enumerate(self.names.items())
            ],
            "set_desktop_name": self._set,
            "window_desktop_id": lambda h: self.window_desk[h],
            "find_windows": lambda pid: list(self.windows.get(pid, [])),
            "window_alive": lambda h: h in self.alive,
        }

    def _set(self, desktop, name):
        if self.fail_set:
            raise vd.VirtualDesktopError("boom")
        self.writes.append((desktop, name))
        self.names[desktop] = name
        return name

    def open(self, pid, hwnd, desktop):
        self.windows[pid] = [hwnd]
        self.window_desk[hwnd] = desktop
        self.alive.add(hwnd)

    def close(self, hwnd):
        self.alive.discard(hwnd)


class Clock:

    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(shell, known=("PC-02", "OFFICE-PC", "PC-03")):
    clock = Clock()
    logs = []
    namer = vd.RdpDesktopNamer(
        log=logs.append,
        known_names=lambda: set(known),
        backend=shell.backend(),
        clock=clock,
        short_lived_sec=30,
    )
    namer.track = lambda label, pid: namer._tracked.append(
        vd._Tracked(label, pid, clock(), len(namer._tracked) + 1)
    )
    return (namer, clock, logs)


class PolicyTest(unittest.TestCase):

    def test_names_desktop_only_after_session_window(self):
        shell = FakeShell()
        namer, clock, _ = make(shell)
        namer.track("PC-02", 10)
        self.assertTrue(namer.poll_once())
        self.assertEqual(shell.writes, [])
        shell.open(10, 501, D2)
        namer.poll_once()
        self.assertEqual(shell.names, {D1: "", D2: "PC-02"})

    def test_cancelled_prompt_never_names_and_gives_up(self):
        shell = FakeShell()
        namer, clock, _ = make(shell)
        namer.track("PC-02", 10)
        clock.t += namer.find_timeout_sec + 1
        self.assertFalse(namer.poll_once())
        self.assertEqual(shell.writes, [])

    def test_manual_name_is_kept(self):
        shell = FakeShell({D1: "", D2: "메일"})
        namer, _, logs = make(shell)
        namer.track("PC-02", 10)
        shell.open(10, 501, D2)
        namer.poll_once()
        namer.poll_once()
        self.assertEqual(shell.names[D2], "메일")
        self.assertEqual(shell.writes, [])
        self.assertEqual(sum(("manual name" in m for m in logs)), 1)

    def test_previous_rcm_name_is_replaced(self):
        shell = FakeShell({D1: "", D2: "OFFICE-PC"})
        namer, _, _ = make(shell)
        namer.track("PC-02", 10)
        shell.open(10, 501, D2)
        namer.poll_once()
        self.assertEqual(shell.names[D2], "PC-02")

    def test_two_windows_on_one_desktop_join_in_launch_order(self):
        shell = FakeShell()
        namer, _, _ = make(shell)
        namer.track("PC-02", 10)
        namer.track("OFFICE-PC", 11)
        shell.open(10, 501, D1)
        shell.open(11, 502, D1)
        namer.poll_once()
        self.assertEqual(shell.names[D1], "PC-02 · OFFICE-PC")
        self.assertTrue(namer._is_rcm_name(D2, "PC-02 · OFFICE-PC"))
        shell.close(502)
        clock_now = namer._clock
        namer._clock = lambda: clock_now() + 60
        namer.poll_once()
        self.assertEqual(shell.names[D1], "PC-02")

    def test_move_follows_and_old_desktop_resets(self):
        shell = FakeShell()
        namer, _, _ = make(shell)
        namer.track("PC-02", 10)
        shell.open(10, 501, D1)
        namer.poll_once()
        shell.window_desk[501] = D2
        namer.poll_once()
        self.assertEqual(shell.names, {D1: "", D2: "PC-02"})

    def test_move_does_not_reset_a_name_the_owner_changed(self):
        shell = FakeShell()
        namer, _, _ = make(shell)
        namer.track("PC-02", 10)
        shell.open(10, 501, D1)
        namer.poll_once()
        shell.names[D1] = "작업"
        shell.window_desk[501] = D2
        namer.poll_once()
        self.assertEqual(shell.names, {D1: "작업", D2: "PC-02"})

    def test_close_keeps_name_but_short_failure_resets(self):
        shell = FakeShell()
        namer, clock, _ = make(shell)
        namer.track("PC-02", 10)
        shell.open(10, 501, D1)
        namer.poll_once()
        clock.t += 120
        shell.close(501)
        self.assertFalse(namer.poll_once())
        self.assertEqual(shell.names[D1], "PC-02")
        namer.track("PC-03", 12)
        shell.open(12, 601, D2)
        namer.poll_once()
        self.assertEqual(shell.names[D2], "PC-03")
        clock.t += 5
        shell.close(601)
        namer.poll_once()
        self.assertEqual(shell.names[D2], "")

    def test_same_window_not_claimed_twice(self):
        shell = FakeShell()
        namer, _, _ = make(shell)
        namer.track("PC-02", 10)
        namer.track("OFFICE-PC", 10)
        shell.open(10, 501, D1)
        namer.poll_once()
        self.assertEqual(shell.names[D1], "PC-02")
        self.assertEqual([t.hwnd for t in namer._tracked], [501, 0])

    def test_windows_failures_are_logged_once_and_swallowed(self):
        shell = FakeShell()
        shell.fail_set = True
        namer, _, logs = make(shell)
        namer.track("PC-02", 10)
        shell.open(10, 501, D1)
        namer.poll_once()
        shell.window_desk[501] = D2
        namer.poll_once()
        self.assertEqual(sum(("rename skipped" in m for m in logs)), 1)
        broken = FakeShell()
        b = broken.backend()
        b["list_desktops"] = lambda: (_ for _ in ()).throw(OSError("no shell"))
        n2 = vd.RdpDesktopNamer(log=logs.append, backend=b, clock=Clock())
        n2._tracked.append(vd._Tracked("PC-02", 10, 0, 1))
        broken.open(10, 501, D1)
        self.assertTrue(n2.poll_once())
        self.assertTrue(any(("desktop list skipped" in m for m in logs)))

    def test_normalize_guid(self):
        self.assertEqual(
            vd.normalize_guid("cc183f17-3bd8-43f5-8eeb-6327e4d0d9ce"),
            "{CC183F17-3BD8-43F5-8EEB-6327E4D0D9CE}",
        )
        self.assertEqual(vd.normalize_guid("nope"), "")
        self.assertEqual(vd.normalize_guid(None), "")


class SourceContractTest(unittest.TestCase):

    def test_launch_rdp_hands_pid_to_namer_and_has_switch(self):
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
        with open(os.path.join(root, "ray_monitor.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('"rdp_name_virtual_desktop": True', src)
        self.assertIn("self._name_rdp_desktop(name, proc.pid)", src)
        lay = vd.KNOWN_LAYOUTS[0]
        self.assertEqual(lay["manager"], "{53F5CA0B-158F-4124-900C-057158060B27}")
        self.assertEqual((lay["find_desktop"], lay["set_name"]), (14, 16))


def _session_has_shell() -> bool:
    if sys.platform != "win32" or os.environ.get("RCM_SKIP_LIVE_DESKTOP"):
        return False
    try:
        return vd.supported()
    except Exception:
        return False


@unittest.skipUnless(_session_has_shell(), "no interactive Explorer session")
class LiveWindowsTest(unittest.TestCase):

    def _make_window(self):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32")
        wndproc_t = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        )
        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        proc = wndproc_t(lambda h, m, w, l: user32.DefWindowProcW(h, m, w, l))

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [
                ("style", wintypes.UINT),
                ("lpfnWndProc", wndproc_t),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
            ]

        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW(0, proc, 0, 0, hinst, None, None, None, None, vd.RDP_WINDOW_CLASS)
        user32.RegisterClassW(ctypes.byref(wc))
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        WS_EX_NOACTIVATE, WS_EX_APPWINDOW, WS_OVERLAPPED = (134217728, 262144, 0)
        hwnd = user32.CreateWindowExW(
            WS_EX_NOACTIVATE | WS_EX_APPWINDOW,
            vd.RDP_WINDOW_CLASS,
            "RCM F-71 test",
            WS_OVERLAPPED,
            40,
            40,
            160,
            90,
            None,
            None,
            hinst,
            None,
        )
        self.assertTrue(hwnd, ctypes.get_last_error())
        user32.ShowWindow(hwnd, 4)
        self._keep = (proc, wc)
        self._user32 = user32
        return (user32, int(hwnd))

    def _pump(self, seconds):
        msg = wintypes.MSG()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            while self._user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                self._user32.TranslateMessage(ctypes.byref(msg))
                self._user32.DispatchMessageW(ctypes.byref(msg))
            time.sleep(0.02)

    def _desktop_of(self, hwnd):
        for _ in range(50):
            try:
                return vd.normalize_guid(vd.window_desktop_id(hwnd))
            except vd.VirtualDesktopError:
                self._pump(0.1)
        return vd.normalize_guid(vd.window_desktop_id(hwnd))

    def test_real_window_names_its_desktop_and_restores(self):
        user32, hwnd = self._make_window()
        desktop = self._desktop_of(hwnd)
        before = vd.desktop_name(desktop)
        self.assertIsNotNone(before)
        if before:
            self.skipTest(f"desktop already named {before!r}; not touching it")
        logs = []
        namer = vd.RdpDesktopNamer(log=logs.append, poll_sec=0.2, known_names=lambda: {"RCM-F71-TEST"})
        try:
            self.assertEqual(vd.rdp_windows_for_pids([os.getpid()]), [hwnd])
            namer.track("RCM-F71-TEST", os.getpid())
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and vd.desktop_name(desktop) != "RCM-F71-TEST":
                self._pump(0.2)
            self.assertEqual(vd.desktop_name(desktop), "RCM-F71-TEST", logs)
        finally:
            namer.stop()
            user32.DestroyWindow(hwnd)
            vd.set_desktop_name(desktop, before)
        self.assertEqual(vd.desktop_name(desktop), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)

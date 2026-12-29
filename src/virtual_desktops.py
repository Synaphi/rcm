"""Names the virtual desktop an RDP window runs on."""

from __future__ import annotations
import ctypes
import sys
import threading
import uuid
from ctypes import wintypes

IS_WINDOWS = sys.platform == "win32"
CLSID_IMMERSIVE_SHELL = "{C2F03A33-21F5-47FA-B4BB-156362A2F239}"
CLSID_VDM_INTERNAL = "{C5E0CDCA-7B6E-41B2-9FC4-D93975CC467B}"
CLSID_VDM = "{AA509086-5CA9-4C25-8F95-589D3C07B48A}"
IID_SERVICE_PROVIDER = "{6D5140C1-7436-11CE-8034-00AA006009FA}"
IID_VDM = "{A5CD92FF-29BE-454C-8D04-D82879FB3F1B}"
IID_OBJECT_ARRAY = "{92CA9DCD-5622-4BBA-A805-5E9F541BD8C9}"
KNOWN_LAYOUTS = (
    {
        "label": "win11-24h2",
        "manager": "{53F5CA0B-158F-4124-900C-057158060B27}",
        "desktop": "{3F07F4BE-B107-441A-AF0F-39D82529072C}",
        "get_count": 3,
        "get_desktops": 7,
        "find_desktop": 14,
        "set_name": 16,
        "desktop_get_id": 4,
        "desktop_get_name": 5,
    },
)
HRESULT = ctypes.c_long
CLSCTX_LOCAL_SERVER = 4
COINIT_APARTMENTTHREADED = 2
RPC_E_CHANGED_MODE = -2147417850
TYPE_E_ELEMENTNOTFOUND = 2147647531


class VirtualDesktopError(Exception):

    def __init__(self, message, hresult=0):
        super().__init__(message)
        self.hresult = hresult & 4294967295


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_text(cls, text: str) -> "GUID":
        raw = uuid.UUID(str(text).strip("{}")).bytes_le
        return cls.from_buffer_copy(raw)

    def text(self) -> str:
        return "{" + str(uuid.UUID(bytes_le=bytes(self))).upper() + "}"


def normalize_guid(text) -> str:
    try:
        return "{" + str(uuid.UUID(str(text).strip("{}"))).upper() + "}"
    except (TypeError, ValueError, AttributeError):
        return ""


def _hr(value: int) -> int:
    return ctypes.c_long(value).value


def _check(hr: int, what: str):
    if _hr(hr) < 0:
        raise VirtualDesktopError(f"{what} failed 0x{hr & 4294967295:08X}", hr)


if IS_WINDOWS:
    _ole32 = ctypes.WinDLL("ole32")
    _combase = ctypes.WinDLL("combase")
    _ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    _ole32.CoInitializeEx.restype = HRESULT
    _ole32.CoUninitialize.argtypes = []
    _ole32.CoUninitialize.restype = None
    _ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(GUID),
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    _ole32.CoCreateInstance.restype = HRESULT
    _combase.WindowsCreateString.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    _combase.WindowsCreateString.restype = HRESULT
    _combase.WindowsDeleteString.argtypes = [ctypes.c_void_p]
    _combase.WindowsDeleteString.restype = HRESULT
    _combase.WindowsGetStringRawBuffer.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    _combase.WindowsGetStringRawBuffer.restype = ctypes.c_void_p


def _vcall(obj: ctypes.c_void_p, index: int, restype, argtypes, *args):
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(vtbl[index])(obj, *args)


def _release(obj):
    if obj:
        try:
            _vcall(obj, 2, ctypes.c_ulong, [])
        except Exception:
            pass


def _hstring_text(handle) -> str:
    if not handle:
        return ""
    length = ctypes.c_uint32(0)
    buf = _combase.WindowsGetStringRawBuffer(handle, ctypes.byref(length))
    return ctypes.wstring_at(buf, length.value) if buf else ""


class _ComScope:

    def __enter__(self):
        hr = _hr(_ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED))
        self._balanced = hr >= 0
        if hr < 0 and hr != RPC_E_CHANGED_MODE:
            raise VirtualDesktopError(f"CoInitializeEx 0x{hr & 4294967295:08X}")
        return self

    def __exit__(self, *exc):
        if self._balanced:
            _ole32.CoUninitialize()
        return False


class _Session:

    def __init__(self):
        self.manager = ctypes.c_void_p()
        self.public = ctypes.c_void_p()
        self.layout = None
        shell = ctypes.c_void_p()
        _check(
            _ole32.CoCreateInstance(
                ctypes.byref(GUID.from_text(CLSID_IMMERSIVE_SHELL)),
                None,
                CLSCTX_LOCAL_SERVER,
                ctypes.byref(GUID.from_text(IID_SERVICE_PROVIDER)),
                ctypes.byref(shell),
            ),
            "ImmersiveShell",
        )
        try:
            for layout in KNOWN_LAYOUTS:
                out = ctypes.c_void_p()
                hr = _vcall(
                    shell,
                    3,
                    HRESULT,
                    [ctypes.POINTER(GUID), ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)],
                    ctypes.byref(GUID.from_text(CLSID_VDM_INTERNAL)),
                    ctypes.byref(GUID.from_text(layout["manager"])),
                    ctypes.byref(out),
                )
                if _hr(hr) >= 0 and out:
                    self.manager, self.layout = (out, layout)
                    break
        finally:
            _release(shell)
        _check(
            _ole32.CoCreateInstance(
                ctypes.byref(GUID.from_text(CLSID_VDM)),
                None,
                23,
                ctypes.byref(GUID.from_text(IID_VDM)),
                ctypes.byref(self.public),
            ),
            "VirtualDesktopManager",
        )

    def close(self):
        _release(self.manager)
        _release(self.public)
        self.manager = self.public = None

    def require_layout(self):
        if not self.layout:
            raise VirtualDesktopError("unsupported Windows virtual desktop interface")
        return self.layout

    def window_desktop(self, hwnd: int) -> str:
        out = GUID()
        hr = _vcall(
            self.public,
            4,
            HRESULT,
            [wintypes.HWND, ctypes.POINTER(GUID)],
            wintypes.HWND(hwnd),
            ctypes.byref(out),
        )
        _check(hr, "GetWindowDesktopId")
        text = out.text()
        return "" if text == "{00000000-0000-0000-0000-000000000000}" else text

    def _desktop_info(self, desktop) -> dict:
        lay = self.require_layout()
        gid = GUID()
        _check(
            _vcall(desktop, lay["desktop_get_id"], HRESULT, [ctypes.POINTER(GUID)], ctypes.byref(gid)),
            "GetId",
        )
        name = ctypes.c_void_p()
        _check(
            _vcall(
                desktop,
                lay["desktop_get_name"],
                HRESULT,
                [ctypes.POINTER(ctypes.c_void_p)],
                ctypes.byref(name),
            ),
            "GetName",
        )
        try:
            text = _hstring_text(name)
        finally:
            if name:
                _combase.WindowsDeleteString(name)
        return {"id": gid.text(), "name": text}

    def desktops(self) -> list:
        lay = self.require_layout()
        arr = ctypes.c_void_p()
        _check(
            _vcall(
                self.manager,
                lay["get_desktops"],
                HRESULT,
                [ctypes.POINTER(ctypes.c_void_p)],
                ctypes.byref(arr),
            ),
            "GetDesktops",
        )
        result = []
        try:
            count = ctypes.c_uint(0)
            _check(
                _vcall(arr, 3, HRESULT, [ctypes.POINTER(ctypes.c_uint)], ctypes.byref(count)),
                "IObjectArray.GetCount",
            )
            iid = GUID.from_text(lay["desktop"])
            for index in range(count.value):
                item = ctypes.c_void_p()
                _check(
                    _vcall(
                        arr,
                        4,
                        HRESULT,
                        [ctypes.c_uint, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)],
                        index,
                        ctypes.byref(iid),
                        ctypes.byref(item),
                    ),
                    "IObjectArray.GetAt",
                )
                try:
                    info = self._desktop_info(item)
                finally:
                    _release(item)
                info["index"] = index
                result.append(info)
        finally:
            _release(arr)
        return result

    def set_name(self, desktop_id: str, name: str):
        lay = self.require_layout()
        target = normalize_guid(desktop_id)
        if not target:
            raise VirtualDesktopError("invalid desktop id")
        if target not in {d["id"] for d in self.desktops()}:
            raise VirtualDesktopError("desktop no longer exists")
        desktop = ctypes.c_void_p()
        _check(
            _vcall(
                self.manager,
                lay["find_desktop"],
                HRESULT,
                [ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)],
                ctypes.byref(GUID.from_text(target)),
                ctypes.byref(desktop),
            ),
            "FindDesktop",
        )
        handle = ctypes.c_void_p()
        try:
            if self._desktop_info(desktop)["id"] != target:
                raise VirtualDesktopError("FindDesktop returned another desktop")
            text = str(name or "")
            _check(_combase.WindowsCreateString(text, len(text), ctypes.byref(handle)), "WindowsCreateString")
            _check(
                _vcall(
                    self.manager,
                    lay["set_name"],
                    HRESULT,
                    [ctypes.c_void_p, ctypes.c_void_p],
                    desktop,
                    handle,
                ),
                "SetDesktopName",
            )
        finally:
            if handle:
                _combase.WindowsDeleteString(handle)
            _release(desktop)


_lock = threading.Lock()


def _run(fn):
    if not IS_WINDOWS:
        raise VirtualDesktopError("not Windows")
    with _lock, _ComScope():
        session = _Session()
        try:
            return fn(session)
        finally:
            session.close()


def supported() -> bool:
    try:
        return bool(_run(lambda s: s.layout and s.desktops() is not None))
    except Exception:
        return False


def list_desktops() -> list:
    return _run(lambda s: s.desktops())


def window_desktop_id(hwnd: int) -> str:
    return _run(lambda s: s.window_desktop(int(hwnd)))


def desktop_name(desktop_id: str):
    target = normalize_guid(desktop_id)
    for item in list_desktops():
        if item["id"] == target:
            return item["name"]
    return None


def set_desktop_name(desktop_id: str, name: str) -> str:
    target = normalize_guid(desktop_id)

    def work(session):
        session.set_name(target, name)
        for item in session.desktops():
            if item["id"] == target:
                return item["name"]
        raise VirtualDesktopError("desktop disappeared after rename")

    return _run(work)


RDP_WINDOW_CLASS = "TscShellContainerClass"
NAME_SEPARATOR = " · "


def rdp_windows_for_pids(pids) -> list:
    wanted = {int(p) for p in pids if p}
    if not IS_WINDOWS or not wanted:
        return []
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    found = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if int(pid.value) not in wanted:
                return True
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls, 64)
            if cls.value == RDP_WINDOW_CLASS:
                found.append(int(hwnd))
        except Exception:
            pass
        return True

    user32.EnumWindows(enum_proc(visit), 0)
    return found


def process_family(pid: int) -> set:
    family = {int(pid)}
    try:
        import psutil

        family.update((c.pid for c in psutil.Process(int(pid)).children(recursive=True)))
    except Exception:
        pass
    return family


def window_alive(hwnd: int) -> bool:
    if not IS_WINDOWS:
        return False
    user32 = ctypes.windll.user32
    return bool(user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd))


class _Tracked:
    __slots__ = ("label", "pid", "hwnd", "desktop", "started", "seen", "order")

    def __init__(self, label, pid, started, order):
        self.label, self.pid = (label, pid)
        self.hwnd = 0
        self.desktop = ""
        self.started = started
        self.seen = 0.0
        self.order = order


class RdpDesktopNamer:

    def __init__(
        self,
        log=None,
        known_names=None,
        backend=None,
        clock=None,
        poll_sec=2.0,
        find_timeout_sec=600.0,
        short_lived_sec=30.0,
    ):
        import time as _time

        self._log = log or (lambda _msg: None)
        self._known_names = known_names or (lambda: set())
        self._clock = clock or _time.monotonic
        self.poll_sec = poll_sec
        self.find_timeout_sec = find_timeout_sec
        self.short_lived_sec = short_lived_sec
        b = backend or {}
        self._list = b.get("list_desktops", list_desktops)
        self._set = b.get("set_desktop_name", set_desktop_name)
        self._window_desktop = b.get("window_desktop_id", window_desktop_id)
        self._find_windows = b.get("find_windows", lambda pid: rdp_windows_for_pids(process_family(pid)))
        self._alive = b.get("window_alive", window_alive)
        self._tracked: list = []
        self._applied: dict = {}
        self._order = 0
        self._warned: set = set()
        self._lock = threading.Lock()
        self._thread = None
        self._stop = threading.Event()

    def track(self, label: str, pid: int):
        label = str(label or "").strip()
        if not label or not pid:
            return
        with self._lock:
            self._order += 1
            self._tracked.append(_Tracked(label, int(pid), self._clock(), self._order))
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(target=self._loop, name="rdp-desktop-names", daemon=True)
                self._thread.start()

    def stop(self):
        self._stop.set()

    def _is_rcm_name(self, desktop: str, current: str) -> bool:
        if not current:
            return True
        if self._applied.get(desktop) == current:
            return True
        known = {str(n).strip() for n in self._known_names() or () if str(n).strip()}
        parts = [p.strip() for p in current.split(NAME_SEPARATOR.strip())]
        return bool(parts) and all((p in known for p in parts))

    def _warn(self, kind: str, exc):
        if kind not in self._warned:
            self._warned.add(kind)
            self._log(f"rdp desktop name: {kind} skipped: {exc}")

    def _desired(self, desktop: str) -> str:
        labels = []
        for t in sorted(self._tracked, key=lambda x: x.order):
            if t.hwnd and t.desktop == desktop and (t.label not in labels):
                labels.append(t.label)
        return NAME_SEPARATOR.join(labels)

    def _apply(self, desktop: str, wanted: str, names: dict):
        if not desktop or desktop not in names:
            return
        current = names[desktop]
        if current == wanted or not self._is_rcm_name(desktop, current):
            if current != wanted and wanted:
                self._warn(f"manual name on {desktop}", f"kept {current!r}")
            return
        try:
            got = self._set(desktop, wanted)
        except Exception as exc:
            self._warn("rename", exc)
            return
        names[desktop] = got
        if wanted:
            self._applied[desktop] = got
        else:
            self._applied.pop(desktop, None)
        self._log(f"rdp desktop name: {desktop} -> {got or '(default)'}")

    def poll_once(self):
        now = self._clock()
        with self._lock:
            tracked = list(self._tracked)
        if not tracked:
            return False
        try:
            names = {d["id"]: d["name"] for d in self._list()}
        except Exception as exc:
            self._warn("desktop list", exc)
            names = None
        touched = {}
        for t in tracked:
            if not t.hwnd:
                try:
                    hwnds = self._find_windows(t.pid)
                except Exception as exc:
                    self._warn("window lookup", exc)
                    hwnds = []
                taken = {x.hwnd for x in tracked if x is not t}
                hwnds = [h for h in hwnds if h not in taken]
                if hwnds:
                    t.hwnd, t.seen = (hwnds[0], now)
                else:
                    if now - t.started > self.find_timeout_sec:
                        self._drop(t)
                    continue
            if not self._alive(t.hwnd):
                self._drop(t)
                if t.desktop:
                    short = now - t.seen < self.short_lived_sec
                    touched[t.desktop] = "reset" if short else "keep"
                continue
            try:
                desktop = normalize_guid(self._window_desktop(t.hwnd))
            except Exception as exc:
                if getattr(exc, "hresult", 0) != TYPE_E_ELEMENTNOTFOUND:
                    self._warn("window desktop", exc)
                continue
            if desktop and desktop != t.desktop:
                if t.desktop:
                    touched[t.desktop] = "reset"
                t.desktop = desktop
                touched.setdefault(desktop, "keep")
        if names is None:
            return bool(self._tracked)
        with self._lock:
            plan = [(desktop, mode, self._desired(desktop)) for desktop, mode in touched.items()]
        for desktop, mode, wanted in plan:
            if wanted:
                self._apply(desktop, wanted, names)
            elif mode == "reset" and self._applied.get(desktop) == names.get(desktop):
                self._apply(desktop, "", names)
        return bool(self._tracked)

    def _drop(self, t):
        with self._lock:
            if t in self._tracked:
                self._tracked.remove(t)

    def _loop(self):
        with _ComThread():
            while not self._stop.is_set():
                try:
                    if not self.poll_once():
                        break
                except Exception as exc:
                    self._warn("watcher", exc)
                self._stop.wait(self.poll_sec)
        with self._lock:
            self._thread = None
            if self._tracked and (not self._stop.is_set()):
                self._thread = threading.Thread(target=self._loop, name="rdp-desktop-names", daemon=True)
                self._thread.start()


class _ComThread:

    def __enter__(self):
        self._ok = False
        if IS_WINDOWS:
            try:
                self._ok = _hr(_ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)) >= 0
            except Exception:
                self._ok = False
        return self

    def __exit__(self, *exc):
        if self._ok:
            _ole32.CoUninitialize()
        return False

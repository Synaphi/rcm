"""Turns the fleet's readings into alerts: raised, resolved, one-off events."""

from __future__ import annotations
import collections
import re
import socket
import threading
import time
import uuid
from typing import Callable, Optional

OFFLINE_GRACE_SEC = 300.0
RCM_DOWN_GRACE_SEC = 180.0
TEMP_WARN_GRACE_SEC = 300.0
TEMP_CRITICAL_GRACE_SEC = 20.0
DISK_GRACE_SEC = 120.0
CALM_SEC = 900.0
MAX_EVENTS = 200
DISK_FREE_WARN_GB = 40.0
DISK_FREE_MARGIN_GB = 5.0
_OLD_VALUES = ("poller stalled", "metrics stale")
_EXC_NAME_RE = re.compile("^[A-Za-z]+(Error|Timeout|Exception)$")


def _no_answer(error: str) -> bool:
    if not error or "(stale)" in error:
        return False
    return (
        error in ("timeout", "metrics backoff")
        or error.startswith("HTTP ")
        or bool(_EXC_NAME_RE.fullmatch(error))
    )


def _num(value) -> Optional[float]:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


class AlertEngine:

    def __init__(
        self,
        thresholds: Optional[Callable[[], dict]] = None,
        clock: Callable[[], float] = time.time,
        host: Optional[str] = None,
    ):
        self.thresholds = thresholds or (lambda: {})
        self.clock = clock
        self.host = host or socket.gethostname()
        self.boot_id = uuid.uuid4().hex[:12]
        self._lock = threading.Lock()
        self._seq = 0
        self._events: collections.deque = collections.deque(maxlen=MAX_EVENTS)
        self._pending: dict[tuple, float] = {}
        self._active: dict[tuple, dict] = {}
        self._calm: dict[tuple, float] = {}
        self._told_critical: set[tuple] = set()
        self._low_disk: set[str] = set()
        self._unseen: set[tuple] = set()
        self._seen_online: set[str] = set()

    def _emit(self, kind: str, pc: str, severity: str, state: str, message: str, local: bool) -> dict:
        self._seq += 1
        event = {
            "seq": self._seq,
            "id": f"{self.host}:{self.boot_id}:{self._seq}",
            "ts": self.clock(),
            "kind": kind,
            "pc": pc,
            "severity": severity,
            "state": state,
            "message": message,
            "source": self.host,
            "local": local,
        }
        self._events.append(event)
        return event

    def record_event(self, kind: str, severity: str, message: str, pc: Optional[str] = None) -> dict:
        with self._lock:
            return dict(self._emit(kind, pc or self.host, severity, "event", str(message)[:300], True))

    def _conditions(self, nodes: list[dict]) -> dict[tuple, tuple]:
        limits = self.thresholds() or {}
        warn_c = _num(limits.get("temp_warn_c")) or 80.0
        crit_c = _num(limits.get("temp_critical_c")) or 100.0
        disk_pct = _num(limits.get("disk_critical_pct")) or 95.0
        free_gb = _num(limits.get("disk_free_warn_gb"))
        if free_gb is None:
            free_gb = DISK_FREE_WARN_GB
        skip = {str(n).strip().lower() for n in limits.get("alert_offline_skip") or []}
        found: dict[tuple, tuple] = {}
        for node in nodes:
            if not node.get("agent", True):
                continue
            pc = str(node.get("name") or node.get("hostname") or node.get("ip") or "?")
            alive = bool(node.get("alive"))
            if alive:
                self._seen_online.add(pc)
            elif pc in self._seen_online and (not node.get("is_this")) and (pc.lower() not in skip):
                found["offline", pc] = ("warn", f"{pc} went offline (Tailscale)", OFFLINE_GRACE_SEC)
                continue
            if not alive:
                continue
            error = str(node.get("metrics_error") or "")
            if not node.get("is_this") and _no_answer(error):
                found["rcm-down", pc] = (
                    "critical",
                    f"{pc} is online but its RCM does not answer ({error[:80]})",
                    RCM_DOWN_GRACE_SEC,
                )
                continue
            if error.startswith(_OLD_VALUES):
                found["metrics-stalled", pc] = (
                    "warn",
                    f"{pc} RCM answers but its sensor poller is stalled ({error[:60]})",
                    RCM_DOWN_GRACE_SEC,
                )
            temp = _num(node.get("temp_cpu_pkg"))
            if temp is not None and temp >= crit_c:
                found["temp", pc] = (
                    "critical",
                    f"{pc} CPU {temp:.0f}°C (critical {crit_c:.0f}°C)",
                    TEMP_CRITICAL_GRACE_SEC,
                )
            elif temp is not None and temp >= warn_c:
                found["temp", pc] = (
                    "warn",
                    f"{pc} CPU {temp:.0f}°C (warning {warn_c:.0f}°C)",
                    TEMP_WARN_GRACE_SEC,
                )
            for disk in node.get("disks") or []:
                if not isinstance(disk, dict) or error.startswith(_OLD_VALUES):
                    continue
                if str(disk.get("drive") or "").upper()[:2] != "C:":
                    continue
                pct = _num(disk.get("pct"))
                if not disk.get("present") or pct is None:
                    continue
                free = _num(disk.get("free_gb"))
                limit = free_gb
                if pc in self._low_disk and ("disk", pc) in self._active:
                    limit += DISK_FREE_MARGIN_GB
                low = free_gb > 0 and free is not None and (free < limit)
                if low:
                    self._low_disk.add(pc)
                elif ("disk", pc) not in self._active:
                    self._low_disk.discard(pc)
                if pct >= disk_pct:
                    found["disk", pc] = (
                        "critical",
                        f"{pc} C: {pct:.0f}% full" + (f" ({free:.1f} GB free)" if free is not None else ""),
                        DISK_GRACE_SEC,
                    )
                elif low:
                    found["disk", pc] = (
                        "warn",
                        f"{pc} C: {free:.1f} GB free ({pct:.0f}% full, warning below {free_gb:.0f} GB)",
                        DISK_GRACE_SEC,
                    )
        return found

    @staticmethod
    def _unknown(nodes: list[dict]) -> set[tuple]:
        unknown = set()
        for node in nodes:
            if not node.get("agent", True):
                continue
            pc = str(node.get("name") or node.get("hostname") or node.get("ip") or "?")
            if not node.get("alive"):
                unknown |= {(k, pc) for k in ("temp", "disk", "rcm-down", "metrics-stalled")}
                continue
            if _no_answer(str(node.get("metrics_error") or "")):
                unknown |= {(k, pc) for k in ("temp", "disk", "metrics-stalled")}
            if str(node.get("metrics_error") or "").startswith(_OLD_VALUES):
                unknown.add(("disk", pc))
            if _num(node.get("temp_cpu_pkg")) is None:
                unknown.add(("temp", pc))
            if not any(
                (
                    isinstance(d, dict)
                    and d.get("present")
                    and (str(d.get("drive") or "").upper()[:2] == "C:")
                    and (_num(d.get("pct")) is not None)
                    for d in node.get("disks") or []
                )
            ):
                unknown.add(("disk", pc))
        return unknown

    def observe(self, nodes: list[dict]) -> list[dict]:
        now = self.clock()
        out = []
        with self._lock:
            found = self._conditions(nodes)
            unknown = self._unknown(nodes)
            self._unseen = {key for key in self._active if key in unknown and key not in found}
            for key in list(self._active):
                if key not in found:
                    if key in unknown:
                        self._calm.pop(key, None)
                        continue
                    self._calm.setdefault(key, now)
                if now - self._calm.get(key, now) >= CALM_SEC:
                    alert = self._active.pop(key)
                    self._calm.pop(key, None)
                    self._told_critical.discard(key)
                    out.append(
                        self._emit(key[0], key[1], "info", "resolved", f"resolved: {alert['message']}", False)
                    )
            for key, (severity, message, grace) in found.items():
                active = self._active.get(key)
                if active:
                    self._calm.pop(key, None)
                    escalated = severity == "critical" and key not in self._told_critical
                    active.update(severity=severity, message=message)
                    if escalated:
                        self._told_critical.add(key)
                    if escalated:
                        out.append(self._emit(key[0], key[1], severity, "raised", message, False))
                    continue
                first = self._pending.setdefault(key, now)
                if now - first >= grace:
                    self._pending.pop(key, None)
                    self._active[key] = {
                        "kind": key[0],
                        "pc": key[1],
                        "severity": severity,
                        "message": message,
                        "since": first,
                    }
                    if severity == "critical":
                        self._told_critical.add(key)
                    out.append(self._emit(key[0], key[1], severity, "raised", message, False))
            for key in list(self._pending):
                if key not in found:
                    self._pending.pop(key, None)
        return [dict(e) for e in out]

    def payload(self, since="") -> dict:
        try:
            since_seq = int(since or 0)
        except (TypeError, ValueError):
            since_seq = 0
        with self._lock:
            events = [dict(e) for e in self._events if e["seq"] > since_seq]
            active = [
                dict(a)
                for key, a in self._active.items()
                if key not in self._calm and key not in self._unseen
            ]
            seq = self._seq
        active.sort(key=lambda a: (a["severity"] != "critical", a["since"]))
        return {
            "ok": True,
            "host": self.host,
            "boot_id": self.boot_id,
            "seq": seq,
            "ts": self.clock(),
            "active": active,
            "events": events,
        }


class ToastPicker:

    def __init__(self):
        self._seen: dict[str, float] = {}
        self._primed = False

    @staticmethod
    def urgent(event: dict) -> bool:
        if event.get("state") == "resolved":
            return False
        return event.get("severity") == "critical" or event.get("kind") == "disk"

    def pick(self, events: list[dict], now: Optional[float] = None) -> list[dict]:
        now = time.time() if now is None else now
        fresh = []
        for event in events or []:
            key = str(event.get("id") or "")
            if not key or key in self._seen:
                continue
            self._seen[key] = now
            if self._primed and self.urgent(event):
                fresh.append(event)
        self._primed = True
        for key in [k for k, t in self._seen.items() if now - t > 86400]:
            del self._seen[key]
        return fresh


def toast_text(event: dict) -> tuple[str, str]:
    labels = {
        "rcm-down": "RCM not answering",
        "temp": "CPU temperature critical",
        "disk": "C: drive full or low",
    }
    title = f"RCM: {event.get('pc') or '?'} - " + labels.get(
        str(event.get("kind")), str(event.get("kind") or "alert")
    )
    return (title[:63], str(event.get("message") or "")[:250])


def fleet_payload(local: dict, rows: list[dict], since_ts=None) -> dict:
    try:
        since = float(since_ts) if since_ts not in (None, "") else 0.0
    except (TypeError, ValueError):
        since = 0.0
    events, seen = ([], set())
    sources = [local] + [r.get("data") for r in rows if r.get("state") == "ok" and (not r.get("is_self"))]
    for index, data in enumerate(sources):
        if not isinstance(data, dict):
            continue
        for event in data.get("events") or []:
            if not isinstance(event, dict) or event.get("id") in seen:
                continue
            if index and (not event.get("local")):
                continue
            if float(event.get("ts") or 0) <= since:
                continue
            seen.add(event.get("id"))
            events.append(event)
    events.sort(key=lambda e: float(e.get("ts") or 0))
    unreachable = [
        r.get("name") or r.get("ip")
        for r in rows
        if r.get("state") in ("unreachable", "unsupported") and (not r.get("is_self"))
    ]
    return {
        "ok": True,
        "host": local.get("host"),
        "ts": time.time(),
        "active": local.get("active") or [],
        "events": events,
        "not_asked": unreachable,
    }

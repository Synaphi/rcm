"""Gets the PC list from `tailscale status --json`."""

from __future__ import annotations
import ipaddress
import json
import os
import shutil
import subprocess
import threading
import time
from typing import Callable, Optional

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DEFAULT_OS_FILTER = ("windows", "linux")
_DEFAULT_EXE = os.path.join(
    os.environ.get("ProgramFiles") or "C:\\Program Files", "Tailscale", "tailscale.exe"
)


def find_tailscale_exe() -> Optional[str]:
    for candidate in (shutil.which("tailscale"), _DEFAULT_EXE):
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def read_status_json(exe: Optional[str] = None, timeout: float = 8.0) -> dict:
    exe = exe or find_tailscale_exe()
    if not exe:
        raise FileNotFoundError("tailscale.exe not found")
    proc = subprocess.Popen(
        [exe, "status", "--json"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW,
    )
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass
        raise TimeoutError(f"tailscale status exceeded {timeout:g}s")
    if proc.returncode != 0:
        detail = (err or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(f"tailscale status exit {proc.returncode}: {detail[:200]}")
    return json.loads(out.decode("utf-8"))


def _ipv4(addresses) -> str:
    for raw in addresses or []:
        try:
            if ipaddress.ip_address(str(raw)).version == 4:
                return str(raw)
        except ValueError:
            continue
    return ""


def _label(peer: dict) -> str:
    hostname = str(peer.get("HostName") or "").strip()
    dns = str(peer.get("DNSName") or "").strip().rstrip(".")
    dns_label = dns.split(".", 1)[0] if dns else ""
    if dns_label and dns_label.lower() != hostname.lower():
        return dns_label
    return hostname or dns_label


def _last_seen(peer: dict) -> str:
    value = str(peer.get("LastSeen") or "")
    return "" if value.startswith("0001-") else value


def parse_status(payload: dict, os_filter=DEFAULT_OS_FILTER) -> list[dict]:
    allowed = {str(x).strip().lower() for x in os_filter or () if str(x).strip()}
    if not isinstance(payload, dict):
        raise ValueError("tailscale status payload must be an object")
    entries = []
    self_peer = payload.get("Self")
    if isinstance(self_peer, dict):
        entries.append((self_peer, True))
    peers = payload.get("Peer") or {}
    if isinstance(peers, dict):
        entries.extend(((peer, False) for peer in peers.values() if isinstance(peer, dict)))
    nodes = []
    seen = set()
    for peer, is_self in entries:
        ip = _ipv4(peer.get("TailscaleIPs"))
        if not ip or ip in seen:
            continue
        os_name = str(peer.get("OS") or "").lower()
        if allowed and os_name not in allowed:
            continue
        seen.add(ip)
        nodes.append(
            {
                "ip": ip,
                "ts_name": _label(peer),
                "hostname": str(peer.get("HostName") or ""),
                "dns_name": str(peer.get("DNSName") or "").rstrip("."),
                "os": os_name,
                "online": bool(peer.get("Online")) or is_self,
                "agent": os_name == "windows",
                "last_seen": _last_seen(peer),
                "is_self": is_self,
            }
        )
    return nodes


def apply_overrides(ts_nodes: list[dict], overrides: dict) -> list[dict]:
    overrides = overrides if isinstance(overrides, dict) else {}
    merged = []
    for node in ts_nodes:
        extra = overrides.get(node["ip"])
        extra = extra if isinstance(extra, dict) else {}
        if extra.get("hidden"):
            continue
        record = dict(node)
        record["name"] = str(extra.get("name") or "").strip() or node["ts_name"] or node["ip"]
        record["rdp_user"] = str(extra.get("rdp_user") or "").strip()
        try:
            port = int(extra.get("rdp_port") or 3389)
        except (TypeError, ValueError):
            port = 3389
        record["rdp_port"] = port if 1 <= port <= 65535 else 3389
        merged.append(record)
    return merged


def overrides_from_legacy_nodes(nodes) -> dict:
    result = {}
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        ip = str(node.get("ip") or "").strip()
        if not ip:
            continue
        entry = {}
        name = str(node.get("name") or "").strip()
        if name and name != ip:
            entry["name"] = name
        rdp_user = str(node.get("rdp_user") or "").strip()
        if rdp_user:
            entry["rdp_user"] = rdp_user
        try:
            port = int(node.get("rdp_port") or 3389)
        except (TypeError, ValueError):
            port = 3389
        if port != 3389:
            entry["rdp_port"] = port
        if entry:
            result[ip] = entry
    return result


class TailscaleInventory(threading.Thread):

    def __init__(
        self,
        on_change: Callable[[list[dict], str], None],
        interval: float = 30.0,
        os_filter=DEFAULT_OS_FILTER,
        reader: Callable[[], dict] = read_status_json,
        initial: Optional[list[dict]] = None,
    ):
        super().__init__(daemon=True, name="TailscaleInventory")
        self.on_change = on_change
        self.interval = max(5.0, float(interval))
        self.os_filter = os_filter
        self.reader = reader
        self.nodes: list[dict] = list(initial or [])
        self.error = ""
        self.updated = 0.0
        self._halt = threading.Event()
        self._wake = threading.Event()

    def poll_once(self) -> bool:
        try:
            payload = self.reader()
            state = str((payload or {}).get("BackendState") or "Running")
            if state != "Running":
                raise RuntimeError(f"Tailscale is {state}")
            nodes = parse_status(payload, self.os_filter)
            if not nodes and self.nodes:
                raise RuntimeError("Tailscale returned no devices")
            error = ""
        except Exception as exc:
            nodes = self.nodes
            error = f"{type(exc).__name__}: {exc}"
        changed = nodes != self.nodes or error != self.error
        self.nodes = nodes
        self.error = error
        if not error:
            self.updated = time.time()
        return changed

    def refresh(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._halt.set()
        self._wake.set()

    def run(self) -> None:
        while not self._halt.is_set():
            changed = self.poll_once()
            if self._halt.is_set():
                break
            if changed:
                try:
                    self.on_change(list(self.nodes), self.error)
                except Exception:
                    pass
            self._wake.wait(self.interval)
            self._wake.clear()

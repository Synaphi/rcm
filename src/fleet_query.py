"""Asks every PC's RCM agent the same question side by side."""

from __future__ import annotations
import json
import socket
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Callable, Optional

DEFAULT_PORT = 8866
DEFAULT_TIMEOUT_SEC = 4.0
_MAX_BODY = 2 * 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):

    def redirect_request(self, *_args, **_kwargs):
        return None


open_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect).open


def fetch_json(
    ip: str, path: str, port: int = DEFAULT_PORT, timeout: float = DEFAULT_TIMEOUT_SEC
) -> tuple[str, Optional[dict]]:
    url = f"http://{ip}:{int(port)}{path}"
    try:
        with open_direct(url, timeout=timeout) as resp:
            raw = resp.read(_MAX_BODY + 1)
        if len(raw) > _MAX_BODY:
            return ("unreachable", {"error": "response too large"})
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            return ("unreachable", {"error": "response is not an object"})
        return ("ok", payload)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return ("unsupported", {"error": f"RCM on this PC is older (no {path} endpoint)"})
        return ("unreachable", {"error": f"HTTP {exc.code}"})
    except Exception as exc:
        return ("unreachable", {"error": f"{type(exc).__name__}: {exc}"[:200]})


def node_row(node: dict) -> dict:
    return {
        "name": str(node.get("name") or node.get("ts_name") or node.get("hostname") or node.get("ip") or ""),
        "hostname": str(node.get("hostname") or ""),
        "ip": str(node.get("ip") or ""),
        "os": str(node.get("os") or ""),
        "is_self": bool(node.get("is_self")),
    }


def gather(
    nodes: list[dict],
    path: str,
    local_fn: Callable[[], dict],
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    fetch: Callable[..., tuple[str, Optional[dict]]] = fetch_json,
    deadline: float = 12.0,
) -> list[dict]:
    rows: list[dict] = []
    jobs = []
    self_rows: list[dict] = []
    if not any((isinstance(n, dict) and n.get("is_self") for n in nodes or [])):
        nodes = [
            {
                "name": socket.gethostname(),
                "hostname": socket.gethostname(),
                "ip": "127.0.0.1",
                "os": "windows",
                "online": True,
                "agent": True,
                "is_self": True,
            }
        ] + list(nodes or [])
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        row = node_row(node)
        rows.append(row)
        if row["is_self"]:
            self_rows.append(row)
        elif not node.get("agent"):
            row["state"], row["data"] = ("no-agent", None)
        elif not node.get("online"):
            row["state"], row["data"] = ("offline", None)
        elif not row["ip"]:
            row["state"], row["data"] = ("unreachable", {"error": "no IP"})
        else:
            jobs.append(row)
    pool = futures = None
    if jobs:
        pool = ThreadPoolExecutor(max_workers=min(8, len(jobs)), thread_name_prefix="FleetQuery")
        futures = {pool.submit(fetch, r["ip"], path, port=port, timeout=timeout): r for r in jobs}
    started = time.monotonic()
    for row in self_rows:
        try:
            row["state"], row["data"] = ("ok", local_fn())
        except Exception as exc:
            row["state"] = "unreachable"
            row["data"] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
    if futures:
        left = max(0.0, deadline - (time.monotonic() - started))
        done, _pending = wait(futures, timeout=left)
        pool.shutdown(wait=False, cancel_futures=True)
        for future, row in futures.items():
            if future in done:
                try:
                    row["state"], row["data"] = future.result()
                except Exception as exc:
                    row["state"] = "unreachable"
                    row["data"] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
            else:
                row["state"] = "unreachable"
                row["data"] = {"error": f"no answer within {deadline:g}s"}
    return rows

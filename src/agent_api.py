"""GET /agent: what this agent answers, so a script or an AI needs no other list."""
from __future__ import annotations

import socket

from app_paths import INSTALL_DIR
from release_info import BUILD_TAG, DISPLAY_VERSION


def _get(path: str, use: str) -> dict:
    return {"method": "GET", "path": path, "use": use}


def _post(path: str, header: str, body: dict, use: str) -> dict:
    return {"method": "POST", "path": path, "headers": {"X-RCM-Control": header}, "body": body, "use": use}


ENDPOINTS = [
    _get("/agent", "This list."),
    _get("/health", "Version and state. Process details are only given to this PC itself."),
    _get("/metrics", "CPU, memory, disks, network, temperatures and power right now."),
    _get("/temps", "Temperatures and power only."),
    _get("/apps", "Setup tab items of this PC. ?refresh=1 checks again first."),
    _get("/apps/fleet", "The same for every PC."),
    _get("/tasks", "Scripts registered in this PC's tasks.json and their recent runs."),
    _get("/tasks/fleet", "The same for every PC."),
    _get("/alerts", "Problems seen now ('active') and 'events'. ?since=<seq> gives newer events."),
    _get("/alerts/fleet", "This PC's view plus every other PC's own events. ?since_ts=<unix time>."),
]
ACTIONS = [
    _post("/apps/install", "apps-v1", {"id": "<id from /apps>"}, "Install one Setup item on the PC you call."),
    _post("/apps/uninstall", "apps-v1", {"id": "<id from /apps>"}, "Remove an item that defines an uninstall."),
    _post("/tasks/run", "tasks-v1", {"id": "<id from /tasks>"}, "Run one registered script. No path or argument is accepted."),
    _post("/tasks/stop", "tasks-v1", {"run_id": "<run_id from /tasks>"}, "End one running script and what it started."),
]
RULES = [
    "GET only reads. Actions change a PC: call them only when its owner asked.",
    "Actions are accepted only from the addresses in the PC's controller_ips setting. It is empty by default, and 127.0.0.1 has to be listed too.",
    "RCM never asks for, stores or returns a password.",
]


def manifest(port: int = 8866) -> dict:
    return {
        "ok": True, "app": "RCM (Ray Cluster Manager)", "version": DISPLAY_VERSION, "build_tag": BUILD_TAG,
        "host": socket.gethostname(), "port": int(port), "guide": INSTALL_DIR + "\\AI_GUIDE.md",
        "reach": f"This PC: http://127.0.0.1:{int(port)}. Another PC: http://<its Tailscale IP>:{int(port)}.",
        "endpoints": ENDPOINTS, "actions": ACTIONS, "rules": RULES,
    }

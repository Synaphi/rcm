"""Where RCM keeps the files that decide what it may run.

RCM runs elevated, so only an administrator may change those files: the program,
apps.json, tasks.json and every script must be below Program Files.
"""
from __future__ import annotations

INSTALL_DIR = "C:\\Program Files\\RayClusterManager"


def script_problem(path) -> str:
    """"" when the path is a .ps1 below INSTALL_DIR, else why it is refused."""
    text = str(path or "").strip().replace("/", "\\")
    inside = text.lower().startswith(INSTALL_DIR.lower() + "\\")
    rest = text[len(INSTALL_DIR) + 1:]
    bad_part = any(not part.strip(" .") for part in rest.split("\\"))
    bad_char = any(c in '<>:"|?*' or ord(c) < 32 for c in rest)
    if not inside or not text.lower().endswith(".ps1") or bad_part or bad_char:
        return f"ps1 path must be a .ps1 under {INSTALL_DIR}"
    return ""

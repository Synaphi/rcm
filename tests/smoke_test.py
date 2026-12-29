"""Starts a built EXE in an empty temporary profile on port 18966 and checks its answers.

    python smoke_test.py ..\\dist\\RayClusterManager.exe

An RCM already running on this PC, and its settings, are not touched.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

PORT = 18966
REMOVED = (
    "/browsers",
    "/whoami",
    "/weblogin/list",
    "/browser/debug",
    "/usage",
    "/nas-share",
    "/self-update",
    "/rdp-password",
)


def ask(path, method="GET", headers=None, body=None):
    request = urllib.request.Request(
        f"http://127.0.0.1:{PORT}{path}", method=method, data=body, headers=headers or {}
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def expect(what, ok):
    if not ok:
        raise RuntimeError(f"failed: {what}")
    print("  ok:", what)


def main() -> int:
    box = Path(tempfile.mkdtemp(prefix="rcm-smoke-"))
    env = {
        k: os.environ[k]
        for k in (
            "SystemRoot",
            "windir",
            "ComSpec",
            "SystemDrive",
            "OS",
            "NUMBER_OF_PROCESSORS",
            "PROCESSOR_ARCHITECTURE",
        )
        if k in os.environ
    }
    for name, folder in (
        ("APPDATA", "Roaming"),
        ("LOCALAPPDATA", "Local"),
        ("TEMP", "Temp"),
        ("TMP", "Temp"),
    ):
        (box / folder).mkdir(exist_ok=True)
        env[name] = str(box / folder)
    env.update(
        USERPROFILE=str(box),
        PATH=r"C:\Windows\System32;C:\Windows",
        ProgramFiles=str(box / "none"),
        RCM_SKIP_UAC_FOR_TESTS="1",
        RCM_TEST_BYPASS_SINGLETON="1",
        RCM_TEST_DISABLE_DUPLICATE_GUARD="1",
        RCM_TEST_DISABLE_WATCHDOG="1",
        RCM_TEST_TEMP_PORT=str(PORT),
        RCM_TEST_QUIT_AFTER_MS="25000",
    )
    exe = box / "RCMTry.exe"
    shutil.copy2(sys.argv[1], exe)
    process = subprocess.Popen([str(exe)], env=env, cwd=box)
    log = box / "Roaming" / "RayClusterManager" / "ray_monitor.log"
    try:
        started, health = time.time(), None
        while time.time() - started < 60 and process.poll() is None and not health:
            try:
                health = ask("/health")[1]
            except OSError:
                time.sleep(0.5)
        expect("the EXE starts and answers", bool(health))
        time.sleep(5)
        metrics = ask("/metrics")[1]
        expect(
            "CPU and memory are measured",
            metrics.get("os_cpu_pct") is not None and metrics.get("ram_total_gb"),
        )
        expect("the sensor library loads", "import" not in str(metrics.get("error") or "").lower())
        expect(
            "a foreign Host header is refused",
            ask("/metrics", headers={"Host": "evil.example.com"})[0] == 403,
        )
        action = {"X-RCM-Control": "apps-v1", "Content-Type": "application/json"}
        expect(
            "a web page cannot start an install",
            ask("/apps/install", "POST", action | {"Origin": "https://evil.example.com"}, b'{"id":"none"}')[0]
            == 403,
        )
        expect(
            "an action without its header is refused",
            ask("/apps/install", "POST", {}, b'{"id":"none"}')[0] == 403,
        )
        expect(
            "programs on this PC may not start one either",
            ask("/apps/install", "POST", action, b'{"id":"none"}')[0] == 403,
        )
        for path in REMOVED:
            if ask(path)[0] != 404 or ask(path, "POST", {}, b"{}")[0] != 404:
                raise RuntimeError(f"{path} still answers")
        expect("no endpoint for accounts, passwords, browsers or remote updates", True)
        expect("it ends cleanly", process.wait(60) == 0)
        expect("no error in the log", "Traceback" not in log.read_text(encoding="utf-8", errors="replace"))
        print("PASS", health.get("version"), health.get("build_tag"))
        return 0
    except Exception as exc:
        print("FAIL", type(exc).__name__, exc)
        if log.exists():
            print(log.read_text(encoding="utf-8", errors="replace")[-4000:])
        return 1
    finally:
        if process.poll() is None:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
            time.sleep(1)
        shutil.rmtree(box, ignore_errors=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    raise SystemExit(main())

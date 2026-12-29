"""Runs every test_*.py, each in its own process with its own empty profile.

    python run_tests.py            all
    python run_tests.py -k ui      only names that contain "ui"

Tests that open windows run one at a time, the others side by side.
"""

import argparse
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
WINDOWS = {
    "test_process_cleanup_runtime_ui",
    "test_runtime_dpi_widgets",
    "test_settings_cleanup_runtime_ui",
    "test_tasks_ui",
    "test_ui_layout",
    "test_virtual_desktops",
}


def run(path: Path):
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="rcm-test-", ignore_cleanup_errors=True) as profile:
        env = os.environ | {"APPDATA": profile, "RCM_TEST_PROFILE": profile, "PYTHONUTF8": "1"}
        env.setdefault(
            "RCM_SKIP_LIVE_DESKTOP", "1"
        )  # set it to "" to rename a real virtual desktop for a moment
        try:
            done = subprocess.run(
                [sys.executable, str(path)],
                env=env,
                cwd=HERE,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=300,
            )
            code, text = done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")
        except subprocess.TimeoutExpired:
            code, text = 124, "timed out"
    print(f"{'ok  ' if code == 0 else 'FAIL'} {path.stem} ({time.monotonic() - started:.1f}s)", flush=True)
    return path.stem, code, text


def main() -> int:
    sys.stdout.reconfigure(errors="replace")
    options = argparse.ArgumentParser()
    options.add_argument("-k", default="")
    word = options.parse_args().k
    tests = [p for p in sorted(HERE.glob("test_*.py")) if word in p.stem]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(run, [p for p in tests if p.stem not in WINDOWS]))
    results += [run(p) for p in tests if p.stem in WINDOWS]
    failed = [r for r in results if r[1]]
    for name, code, text in failed:
        print(f"\n--- {name} (exit {code})\n{text[-6000:]}")
    print(f"{len(results) - len(failed)} of {len(results)} passed")
    return 1 if failed or not results else 0


if __name__ == "__main__":
    raise SystemExit(main())

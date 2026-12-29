"""Lets a test import RCM's modules from ../src and keeps it off this PC's own settings."""

import os
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))
os.environ["RCM_SKIP_UAC_FOR_TESTS"] = "1"
if not os.environ.get("RCM_TEST_PROFILE"):
    os.environ["RCM_TEST_PROFILE"] = os.environ["APPDATA"] = tempfile.mkdtemp(prefix="rcm-test-")

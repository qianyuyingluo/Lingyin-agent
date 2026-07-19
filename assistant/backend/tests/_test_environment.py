from __future__ import annotations

import atexit
import os
import shutil
import tempfile
from pathlib import Path


TEST_ROOT = Path(tempfile.mkdtemp(prefix="lingyin-backend-tests-"))
os.environ["BACKEND_STORAGE_DIR"] = str(TEST_ROOT / "storage")
os.environ["DATABASE_URL"] = "sqlite:///" + (TEST_ROOT / "lingyin.sqlite3").as_posix()


@atexit.register
def _cleanup() -> None:
    shutil.rmtree(TEST_ROOT, ignore_errors=True)

from __future__ import annotations

import os
import sys
from pathlib import Path

from app.core.config import BACKEND_DIR


def assistant_ui_dir() -> Path:
    configured = os.environ.get("LINGYIN_BUBBLE_UI_DIR", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    bundle_root = getattr(sys, "_MEIPASS", None)
    if bundle_root:
        return Path(bundle_root) / "assistant-ui"
    return BACKEND_DIR.parent / "ui" / "dist"

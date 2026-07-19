from __future__ import annotations

import argparse
import importlib
import os
import runpy
import sys
import threading
import time
from pathlib import Path

import psutil
import uvicorn


_ANALYSIS_IMPORTS = (
    "numpy",
    "pandas",
    "scipy",
    "matplotlib",
    "seaborn",
    "openpyxl",
    "xlsxwriter",
    "docx",
    "pptx",
    "PIL",
    "pypdf",
    "reportlab",
    "xlrd",
)


def _run_analysis_worker(arguments: list[str]) -> int:
    """Run the generated sandbox guard and user source inside a frozen child."""

    if len(arguments) != 2:
        return 64
    runner = Path(arguments[0]).resolve()
    source = Path(arguments[1]).resolve()
    workspace = Path.cwd().resolve()
    try:
        runner.relative_to(workspace)
        source.relative_to(workspace)
    except ValueError:
        return 65
    if not runner.is_file() or not source.is_file():
        return 66
    sys.argv = [str(runner), str(source)]
    runpy.run_path(str(runner), run_name="__main__")
    return 0


def _probe_analysis_worker() -> int:
    if sys.version_info < (3, 11):
        return 2
    for module in _ANALYSIS_IMPORTS:
        importlib.import_module(module)
    return 0


def _watch_parent(parent_pid: int) -> None:
    try:
        parent = psutil.Process(parent_pid)
        expected_created_at = parent.create_time()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        os._exit(0)

    while True:
        time.sleep(0.5)
        try:
            current = psutil.Process(parent_pid)
            if not current.is_running() or current.create_time() != expected_created_at:
                os._exit(0)
        except psutil.NoSuchProcess:
            os._exit(0)
        except psutil.AccessDenied:
            continue


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "--analysis-worker":
        raise SystemExit(_run_analysis_worker(sys.argv[2:]))
    if len(sys.argv) == 2 and sys.argv[1] == "--analysis-worker-probe":
        raise SystemExit(_probe_analysis_worker())

    parser = argparse.ArgumentParser(description="绫音办公助手后端")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--parent-pid", type=int, help="Exit automatically when the desktop assistant exits.")
    parser.add_argument(
        "--data-dir",
        help="Directory for the SQLite database, uploads, and generated Office files.",
    )
    args = parser.parse_args()

    if args.data_dir:
        data_dir = Path(args.data_dir).expanduser().resolve()
        os.environ["BACKEND_STORAGE_DIR"] = str(data_dir)
        os.environ["DATABASE_URL"] = f"sqlite:///{(data_dir / 'lingyin.sqlite3').as_posix()}"

    if args.parent_pid:
        threading.Thread(
            target=_watch_parent,
            args=(args.parent_pid,),
            name="LingyinParentWatch",
            daemon=True,
        ).start()

    # Keep this as a real import (instead of a Uvicorn import string) so frozen
    # builds include the dedicated Office-only application and all of its routes.
    from app.application import app

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()

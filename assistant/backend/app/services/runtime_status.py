from __future__ import annotations

import platform
import sys
from pathlib import Path

from app.core.config import BACKEND_DIR, get_settings
from app.services.python_sandbox import (
    SANDBOX_READY_IMPORTS,
    SandboxRuntime,
    sandbox_ready,
    sandbox_runtime,
)


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _runtime_source(runtime: SandboxRuntime | None) -> tuple[str, str]:
    if runtime is None:
        return "unavailable", "不可用"
    if runtime.frozen_worker:
        return "bundled", "随程序自带"

    executable = runtime.executable.resolve()
    for environment in (BACKEND_DIR / ".sandbox-venv", BACKEND_DIR / ".venv"):
        if _is_relative_to(executable, environment.resolve()):
            return "project-venv", "项目虚拟环境"

    configured = get_settings().sandbox_python
    if configured:
        try:
            if executable == Path(configured).expanduser().resolve():
                return "configured", "指定的 Python 环境"
        except OSError:
            pass

    current = Path(sys.executable).resolve()
    if executable == current and sys.prefix != getattr(sys, "base_prefix", sys.prefix):
        return "virtualenv", "Python 虚拟环境"
    return "system", "本机 Python"


def python_runtime_status() -> dict[str, object]:
    """Describe the actual interpreter and dependency source used by analysis."""

    runtime = sandbox_runtime()
    source, source_label = _runtime_source(runtime)
    ready = sandbox_ready() if runtime is not None else False
    required = list(SANDBOX_READY_IMPORTS)
    executable = str(runtime.executable.resolve()) if runtime is not None else None
    return {
        "source": source,
        "source_label": source_label,
        "uses_system_python": source == "system",
        "frozen": bool(runtime and runtime.frozen_worker),
        "python_version": platform.python_version(),
        "implementation": platform.python_implementation(),
        "executable": executable,
        "dependencies": {
            "ready": ready,
            "required_count": len(required),
            "verified_count": len(required) if ready else 0,
            "required": required,
        },
    }

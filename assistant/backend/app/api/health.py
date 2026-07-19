from fastapi import APIRouter

from app.services.python_sandbox import sandbox_ready
from app.services.runtime_status import python_runtime_status
from app.services.runtime_paths import assistant_ui_dir


router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
def health() -> dict[str, object]:
    ui_ready = (assistant_ui_dir() / "index.html").is_file()
    runtime = python_runtime_status()
    return {
        "status": "ok",
        "service": "lingyin-office-agent",
        "api_version": 1,
        "capabilities": {
            "office_agent": True,
            "word": True,
            "excel": True,
            "powerpoint": True,
            "python_sandbox": sandbox_ready(),
            "plan_mode": False,
        },
        "ui": {"ready": ui_ready},
        "python_runtime": runtime,
    }

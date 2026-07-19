from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

import _test_environment  # noqa: F401,E402

from app.api import health as health_api
from app.core.config import BACKEND_DIR
from app.services.python_sandbox import SANDBOX_READY_IMPORTS, SandboxRuntime
from app.services.runtime_status import python_runtime_status


class PythonRuntimeStatusTests(unittest.TestCase):
    def test_frozen_backend_reports_bundled_dependencies(self) -> None:
        runtime = SandboxRuntime(Path("C:/Program Files/Lingyin/backend/LingyinAgentBackend.exe"), True)
        with (
            patch("app.services.runtime_status.sandbox_runtime", return_value=runtime),
            patch("app.services.runtime_status.sandbox_ready", return_value=True),
        ):
            status = python_runtime_status()

        self.assertEqual(status["source"], "bundled")
        self.assertEqual(status["source_label"], "随程序自带")
        self.assertFalse(status["uses_system_python"])
        self.assertTrue(status["frozen"])
        dependencies = status["dependencies"]
        self.assertTrue(dependencies["ready"])
        self.assertEqual(dependencies["verified_count"], len(SANDBOX_READY_IMPORTS))

    def test_development_backend_reports_project_virtual_environment(self) -> None:
        runtime = SandboxRuntime(BACKEND_DIR / ".venv" / "Scripts" / "python.exe")
        with (
            patch("app.services.runtime_status.sandbox_runtime", return_value=runtime),
            patch("app.services.runtime_status.sandbox_ready", return_value=False),
        ):
            status = python_runtime_status()

        self.assertEqual(status["source"], "project-venv")
        self.assertEqual(status["source_label"], "项目虚拟环境")
        self.assertFalse(status["dependencies"]["ready"])
        self.assertEqual(status["dependencies"]["verified_count"], 0)

    def test_health_payload_exposes_runtime_status(self) -> None:
        expected = {"source": "bundled", "dependencies": {"ready": True}}
        with (
            patch("app.api.health.python_runtime_status", return_value=expected),
            patch("app.api.health.sandbox_ready", return_value=True),
            patch("app.api.health.assistant_ui_dir", return_value=Path("missing-ui")),
        ):
            payload = health_api.health()

        self.assertEqual(payload["python_runtime"], expected)
        self.assertTrue(payload["capabilities"]["python_sandbox"])


if __name__ == "__main__":
    unittest.main()

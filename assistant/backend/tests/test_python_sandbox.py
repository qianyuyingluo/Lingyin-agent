import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _test_environment  # noqa: F401,E402

from app.core.config import get_settings
from app.services.python_sandbox import (
    PythonSandboxService,
    PythonSandboxWorkspace,
    _reset_sandbox_readiness_cache,
    sandbox_ready,
)


class PythonSandboxTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lingyin-python-sandbox-test-"))
        self.settings = get_settings()
        self.original = {
            "backend_storage_dir": self.settings.backend_storage_dir,
            "sandbox_python": self.settings.sandbox_python,
            "sandbox_timeout_seconds": self.settings.sandbox_timeout_seconds,
            "sandbox_max_output_file_mb": self.settings.sandbox_max_output_file_mb,
            "sandbox_max_output_total_mb": self.settings.sandbox_max_output_total_mb,
            "sandbox_max_memory_mb": self.settings.sandbox_max_memory_mb,
        }
        self.settings.backend_storage_dir = self.temp_dir / "storage"
        self.settings.sandbox_python = Path(sys.executable)
        self.settings.sandbox_timeout_seconds = 2

    def tearDown(self) -> None:
        _reset_sandbox_readiness_cache()
        for key, value in self.original.items():
            setattr(self.settings, key, value)
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _workspace(self) -> PythonSandboxWorkspace:
        root = self.temp_dir / "workspace"
        for name in ("inputs", "outputs", "tmp"):
            (root / name).mkdir(parents=True, exist_ok=True)
        return PythonSandboxWorkspace(message_id="test", root=root, inputs=[])

    def test_executes_code_and_validates_json_output(self) -> None:
        workspace = self._workspace()
        result = asyncio.run(
            workspace.execute(
                "from pathlib import Path\n"
                "Path('outputs/result.json').write_text('{\"answer\": 42}', encoding='utf-8')\n"
                "print('calculated')\n"
            )
        )

        self.assertTrue(result.ok, result.to_tool_payload())
        self.assertIn("calculated", result.stdout)
        self.assertEqual(result.outputs, [{"name": "result.json", "path": "outputs/result.json", "size": 14}])

    def test_reads_mounted_csv_and_generates_png_csv_and_xlsx(self) -> None:
        self.settings.sandbox_timeout_seconds = 15
        workspace = self._workspace()
        (workspace.inputs_dir / "sales.csv").write_text(
            "month,sales\nJan,12\nFeb,18\nMar,30\n",
            encoding="utf-8",
        )
        result = asyncio.run(
            workspace.execute(
                "import matplotlib.pyplot as plt\n"
                "import pandas as pd\n"
                "data = pd.read_csv('inputs/sales.csv')\n"
                "summary = pd.DataFrame({'metric': ['total'], 'value': [data['sales'].sum()]})\n"
                "summary.to_csv('outputs/summary.csv', index=False)\n"
                "summary.to_excel('outputs/summary.xlsx', index=False)\n"
                "plt.bar(data['month'], data['sales'])\n"
                "plt.tight_layout()\n"
                "plt.savefig('outputs/sales.png', dpi=100)\n"
                "plt.close()\n"
            )
        )

        self.assertTrue(result.ok, result.to_tool_payload())
        self.assertEqual(
            [item["name"] for item in result.outputs or []],
            ["sales.png", "summary.csv", "summary.xlsx"],
        )
        self.assertEqual((workspace.outputs_dir / "sales.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertIn("total,60", (workspace.outputs_dir / "summary.csv").read_text(encoding="utf-8"))
        from openpyxl import load_workbook

        workbook = load_workbook(workspace.outputs_dir / "summary.xlsx", read_only=True, data_only=True)
        try:
            self.assertEqual(workbook.active[2][0].value, "total")
            self.assertEqual(workbook.active[2][1].value, 60)
        finally:
            workbook.close()

    def test_blocks_writing_to_mounted_inputs(self) -> None:
        workspace = self._workspace()
        mounted = workspace.inputs_dir / "source.csv"
        mounted.write_text("value\n1\n", encoding="utf-8")
        result = asyncio.run(
            workspace.execute(
                "from pathlib import Path\n"
                "Path('inputs/source.csv').write_text('changed', encoding='utf-8')\n"
            )
        )

        self.assertFalse(result.ok)
        self.assertIn("Writing paths outside outputs/ and tmp/ is blocked", result.stderr)
        self.assertEqual(mounted.read_text(encoding="utf-8"), "value\n1\n")

    def test_rejects_network_import_before_execution(self) -> None:
        result = asyncio.run(self._workspace().execute("import socket\nprint(socket.gethostname())"))

        self.assertFalse(result.ok)
        self.assertIn("blocked", result.policy_error or "")

    def test_blocks_reading_files_outside_workspace(self) -> None:
        secret = self.temp_dir / "outside-secret.txt"
        secret.write_text("must stay private", encoding="utf-8")
        workspace = self._workspace()
        result = asyncio.run(
            workspace.execute(
                "from pathlib import Path\n"
                f"print(Path({str(secret)!r}).read_text(encoding='utf-8'))\n"
            )
        )

        self.assertFalse(result.ok)
        self.assertNotIn("must stay private", result.stdout)
        self.assertIn("outside the sandbox workspace", result.stderr)

    def test_blocks_changing_directory_outside_workspace(self) -> None:
        result = asyncio.run(
            self._workspace().execute("import os\nimport sys\nos.chdir(sys.prefix)\n")
        )

        self.assertFalse(result.ok)
        self.assertIn("Changing directory outside the sandbox workspace", result.stderr)

    def test_blocks_dynamic_import_calls(self) -> None:
        result = asyncio.run(
            self._workspace().execute("import builtins\nbuiltins.__import__('subprocess')\n")
        )

        self.assertFalse(result.ok)
        self.assertIn("blocked", result.policy_error or "")

    def test_runtime_network_guard_does_not_depend_on_ast_imports(self) -> None:
        code = (
            "import builtins\n"
            "loader = getattr(builtins, '_' + '_import' + '__')\n"
            "socket_module = loader('socket')\n"
            "socket_module.socket()\n"
        )
        result = asyncio.run(self._workspace().execute(code))

        self.assertFalse(result.ok)
        self.assertIn("Network access is disabled", result.stderr)

    def test_stops_process_when_output_file_exceeds_limit(self) -> None:
        self.settings.sandbox_max_output_file_mb = 1
        self.settings.sandbox_max_output_total_mb = 2
        result = asyncio.run(
            self._workspace().execute(
                "from pathlib import Path\n"
                "import time\n"
                "Path('outputs/large.txt').write_bytes(b'x' * (3 * 1024 * 1024))\n"
                "time.sleep(5)\n"
            )
        )

        self.assertFalse(result.ok)
        self.assertTrue(result.output_limited)

    def test_stops_process_when_memory_limit_is_exceeded(self) -> None:
        self.settings.sandbox_max_memory_mb = 1
        result = asyncio.run(
            self._workspace().execute("import time\ntime.sleep(5)\n")
        )

        self.assertFalse(result.ok)
        self.assertTrue(result.memory_limited)

    def test_sensitive_parent_environment_is_not_inherited(self) -> None:
        with patch.dict(os.environ, {"OPENAI_API_KEY": "must-not-leak"}):
            result = asyncio.run(
                self._workspace().execute(
                    "import os\nprint(os.environ.get('OPENAI_API_KEY', 'not-present'))\n"
                )
            )

        self.assertTrue(result.ok, result.to_tool_payload())
        self.assertEqual(result.stdout.strip(), "not-present")

    def test_svg_scripts_and_external_references_are_removed(self) -> None:
        workspace = self._workspace()
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" '
            'xmlns:xlink="http://www.w3.org/1999/xlink">'
            '<script>alert(1)</script>'
            '<image xlink:href="https://example.test/image.png" />'
            '<rect width="10" height="10" onclick="alert(1)" style="fill:red" />'
            '</svg>'
        )
        result = asyncio.run(
            workspace.execute(
                "from pathlib import Path\n"
                f"Path('outputs/safe.svg').write_text({svg!r}, encoding='utf-8')\n"
            )
        )
        sanitized = (workspace.outputs_dir / "safe.svg").read_text(encoding="utf-8")

        self.assertTrue(result.ok, result.to_tool_payload())
        self.assertNotIn("script", sanitized)
        self.assertNotIn("example.test", sanitized)
        self.assertNotIn("onclick", sanitized)
        self.assertIn("fill:red", sanitized)

    def test_times_out_runaway_code(self) -> None:
        self.settings.sandbox_timeout_seconds = 1
        result = asyncio.run(self._workspace().execute("while True:\n    pass\n"))

        self.assertFalse(result.ok)
        self.assertTrue(result.timed_out)

    def test_readiness_probe_is_cached_and_invalidated_by_interpreter_mtime(self) -> None:
        python = self.temp_dir / ".sandbox-venv" / "Scripts" / "python.exe"
        python.parent.mkdir(parents=True)
        python.write_bytes(b"fake-python")
        completed = subprocess.CompletedProcess(args=[], returncode=0)

        with (
            patch("app.services.python_sandbox.sandbox_python_path", return_value=python),
            patch("app.services.python_sandbox.subprocess.run", return_value=completed) as run,
        ):
            _reset_sandbox_readiness_cache()
            self.assertTrue(sandbox_ready())
            self.assertTrue(sandbox_ready())
            self.assertEqual(run.call_count, 1)

            current = python.stat()
            os.utime(python, ns=(current.st_atime_ns, current.st_mtime_ns + 1_000_000_000))
            self.assertTrue(sandbox_ready())
            self.assertEqual(run.call_count, 2)
            self.assertIn("numpy", run.call_args.args[0][2])

    def test_failed_readiness_probe_is_briefly_cached(self) -> None:
        python = self.temp_dir / ".sandbox-venv" / "Scripts" / "python.exe"
        python.parent.mkdir(parents=True)
        python.write_bytes(b"fake-python")
        completed = subprocess.CompletedProcess(args=[], returncode=1)

        with (
            patch("app.services.python_sandbox.sandbox_python_path", return_value=python),
            patch("app.services.python_sandbox.subprocess.run", return_value=completed) as run,
        ):
            _reset_sandbox_readiness_cache()
            self.assertFalse(sandbox_ready())
            self.assertFalse(sandbox_ready())
            self.assertEqual(run.call_count, 1)




if __name__ == "__main__":
    unittest.main()

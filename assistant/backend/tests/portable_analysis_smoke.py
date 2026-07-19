from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from openpyxl import load_workbook

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.python_sandbox import _runner_source, _sandbox_environment


def _run(command: list[str], *, cwd: Path, env: dict[str, str], timeout: int) -> subprocess.CompletedProcess[str]:
    kwargs: dict[str, object] = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(
        command,
        check=False,
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        **kwargs,
    )


def verify(executable: Path) -> dict[str, object]:
    executable = executable.resolve()
    if not executable.is_file():
        raise RuntimeError(f"Packaged backend does not exist: {executable}")

    probe_env = os.environ.copy()
    probe_env.update({"MPLBACKEND": "Agg", "PYTHONNOUSERSITE": "1"})
    probe = _run(
        [str(executable), "--analysis-worker-probe"],
        cwd=executable.parent,
        env=probe_env,
        timeout=90,
    )
    if probe.returncode != 0:
        raise RuntimeError(
            "Portable analysis probe failed "
            f"(exit {probe.returncode}).\nstdout:\n{probe.stdout}\nstderr:\n{probe.stderr}"
        )

    with tempfile.TemporaryDirectory(prefix="lingyin-portable-analysis-") as temp_name:
        root = Path(temp_name).resolve()
        for name in ("inputs", "outputs", "tmp"):
            (root / name).mkdir(parents=True, exist_ok=True)
        (root / "inputs" / "sales.csv").write_text(
            "month,sales\nJan,12\nFeb,18\nMar,30\n",
            encoding="utf-8",
        )
        runner = root / "sandbox_runner.py"
        source = root / "user_code.py"
        runner.write_text(_runner_source(False), encoding="utf-8")
        source.write_text(
            """from pathlib import Path
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns
from scipy import stats

data = pd.read_csv('inputs/sales.csv')
slope = stats.linregress(np.arange(len(data)), data['sales']).slope
summary = pd.DataFrame({
    'metric': ['rows', 'total', 'mean', 'slope'],
    'value': [len(data), data['sales'].sum(), data['sales'].mean(), slope],
})
summary.to_csv('outputs/summary.csv', index=False)
summary.to_excel('outputs/summary.xlsx', index=False)
plt.figure(figsize=(4, 3))
sns.barplot(data=data, x='month', y='sales')
plt.tight_layout()
plt.savefig('outputs/sales.png', dpi=120)
plt.close()
try:
    Path('../sandbox-escape.txt').write_text('blocked', encoding='utf-8')
except PermissionError:
    print('outside-write-blocked')
print(f"total={int(data['sales'].sum())}")
""",
            encoding="utf-8",
        )

        completed = _run(
            [str(executable), "--analysis-worker", str(runner), str(source)],
            cwd=root,
            env=_sandbox_environment(executable, root, root / "tmp"),
            timeout=90,
        )
        if completed.returncode != 0:
            raise RuntimeError(
                "Portable analysis execution failed "
                f"(exit {completed.returncode}).\nstdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
            )
        if "outside-write-blocked" not in completed.stdout or "total=60" not in completed.stdout:
            raise RuntimeError(f"Portable analysis emitted unexpected stdout: {completed.stdout!r}")
        if (root.parent / "sandbox-escape.txt").exists():
            raise RuntimeError("Portable analysis escaped the workspace write policy.")

        png = root / "outputs" / "sales.png"
        csv_path = root / "outputs" / "summary.csv"
        xlsx = root / "outputs" / "summary.xlsx"
        if png.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
            raise RuntimeError("Portable matplotlib output is not a PNG.")
        with csv_path.open("r", encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        if rows[1] != {"metric": "total", "value": "60.0"}:
            raise RuntimeError(f"Portable pandas CSV output is incorrect: {rows!r}")
        workbook = load_workbook(xlsx, read_only=True, data_only=True)
        try:
            if workbook.active[3][0].value != "total" or workbook.active[3][1].value != 60:
                raise RuntimeError("Portable openpyxl workbook output is incorrect.")
        finally:
            workbook.close()

        return {
            "probe": "ok",
            "execution": "ok",
            "pngBytes": png.stat().st_size,
            "csvRows": len(rows),
            "xlsxBytes": xlsx.stat().st_size,
            "writeEscape": "blocked",
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify the packaged Lingyin Python analysis worker.")
    parser.add_argument("executable", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.executable), ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata


backend_dir = Path(SPEC).resolve().parent.parent
ui_dir = backend_dir.parent / "ui" / "dist"
if not (ui_dir / "index.html").is_file():
    raise SystemExit(
        f"Assistant UI build is missing at {ui_dir}. Run `npm.cmd run build` in assistant/ui first."
    )

datas = [
    (str(ui_dir), "assistant-ui"),
]
for package in (
    "docx",
    "pptx",
    "openpyxl",
    "matplotlib",
    "scipy",
    "reportlab",
):
    datas += collect_data_files(package)

# OpenAI and Pydantic inspect their installed distribution versions at runtime.
for distribution in ("openai", "pydantic", "pydantic-settings"):
    datas += copy_metadata(distribution)

hiddenimports = []
for package in (
    "uvicorn.lifespan",
    "uvicorn.loops",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
):
    hiddenimports += collect_submodules(package)


def is_runtime_module(name):
    """Leave package tests and benchmarks out of the portable runtime."""

    parts = name.lower().split(".")
    return not any(part in {"tests", "benchmarks"} or part.startswith("test_") for part in parts)


# The backend launches itself in --analysis-worker mode for sandboxed Python
# execution.  Those libraries are imported dynamically by the worker, so they
# must be declared here instead of relying on PyInstaller's static analysis.
for package in (
    "numpy",
    "pandas",
    "scipy",
    "seaborn",
    "openpyxl",
    "xlsxwriter",
    "docx",
    "pptx",
    "pypdf",
    "reportlab",
    "xlrd",
):
    hiddenimports += collect_submodules(package, filter=is_runtime_module)

hiddenimports += [
    "matplotlib",
    "matplotlib.pyplot",
    "matplotlib.backends.backend_agg",
    "matplotlib.backends.backend_mixed",
    "matplotlib.backends.backend_pdf",
    "matplotlib.backends.backend_ps",
    "matplotlib.backends.backend_svg",
    "PIL",
    "PIL.Image",
    "tzdata",
]

a = Analysis(
    [str(backend_dir / "server.py")],
    pathex=[str(backend_dir)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "IPython",
        "jupyter",
        "numpy.tests",
        "pytest",
        "tkinter",
    ],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LingyinAgentBackend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="LingyinAgentBackend",
)

# -*- mode: python ; coding: utf-8 -*-
from glob import glob
import importlib.util
from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

datas, binaries, hiddenimports = [], [], []
for package in ("llama_cpp", "sqlcipher3", "pandas", "bcrypt",
                "openpyxl", "yaml", "cryptography", "qrcode", "PIL",
                "sklearn", "statsmodels", "pytesseract", "pdfplumber", "fastapi",
                "uvicorn", "requests", "rapidocr", "onnxruntime", "webview"):
    # llama.cpp is an optional local-AI runtime and is intentionally absent
    # from the base requirements. Include it when installed, but keep the
    # standard desktop build reproducible without the optional wheel.
    # pywebview is required: without it the app cannot open its window.
    if package == "llama_cpp" and importlib.util.find_spec(package) is None:
        continue
    collected_datas, collected_binaries, collected_hiddenimports = collect_all(package)
    datas += collected_datas
    binaries += collected_binaries + collect_dynamic_libs(package)
    hiddenimports += collected_hiddenimports

datas += [(source, ".") for source in glob("*.py")]
datas += [("README.md", ".")]
datas += [("server", "server"), ("desktop_ui/dist", "desktop_ui/dist")]
# Many first-party imports happen inside functions. Ship every internal package
# as loose files too (PKG-01): without these the packaged exe crashes with
# ModuleNotFoundError on e.g. "from services.commands import ...".
for package_dir in ("services", "ai", "ingestion", "ml", "domain",
                    "ui", "infra"):
    datas += [(package_dir, package_dir)]

a = Analysis(["launcher.py"], pathex=[], binaries=binaries, datas=datas,
             hiddenimports=hiddenimports, excludes=["pytest"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ExpenseTracker", console=False)
coll = COLLECT(exe, a.binaries, a.datas, name="ExpenseTracker")


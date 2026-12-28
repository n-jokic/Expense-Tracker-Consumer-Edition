"""Build desktop_ui/dist when it is missing or older than its source files.

run_server.bat and run_server.ps1 call this on every start, so an update of the
source files never opens old pages against the new API.
"""
import shutil
import subprocess
import sys
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "desktop_ui"


def _older(target: Path, sources) -> bool:
    if not target.is_file():
        return True
    return target.stat().st_mtime < max(path.stat().st_mtime for path in sources)


def main() -> int:
    sources = [path for path in UI.iterdir() if path.suffix in (".html", ".json", ".ts")]
    sources += [path for path in (UI / "src").rglob("*") if path.is_file()]
    if not _older(UI / "dist" / "index.html", sources):
        return 0
    npm = shutil.which("npm")
    if npm is None:
        print("The desktop pages must be built, but npm was not found.\n"
              "Install Node.js (https://nodejs.org/), or start this script from a "
              "terminal where `npm --version` works.")
        return 1
    print("Building the desktop pages...")
    if _older(UI / "node_modules" / ".package-lock.json", [UI / "package-lock.json"]):
        if subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=UI).returncode:
            return 1
    return subprocess.run([npm, "run", "build"], cwd=UI).returncode


if __name__ == "__main__":
    sys.exit(main())

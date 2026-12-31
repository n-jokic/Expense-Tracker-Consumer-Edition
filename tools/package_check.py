"""Works with the packaged program as a user does (NJO-106, NJO-107).

It starts dist/ExpenseTracker/ExpenseTracker.exe with an empty data folder. In the window of
the program, desktop_ui/e2e/package-check.mjs then makes an account, reads a PDF statement and
a photo of a receipt, saves expenses and exports them as an Excel workbook. This script checks
the results. Run build_exe.bat first. For Windows only; nothing leaves the PC.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pymupdf
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "dist" / "ExpenseTracker" / "ExpenseTracker.exe"
RECEIPT = ROOT / "tests" / "fixtures" / "receipts" / "clean-rsd-latin.jpg"
STATEMENT = [("05.12.2026", "LIDL BEOGRAD", "-2.350,40"), ("06.12.2026", "PLATA", "90.000,00"),
             ("07.12.2026", "IDEA 45", "-1.200,00")]
# Excel would run the first three as a formula. The last one must stay as it is.
DESCRIPTIONS = ["=1+1", "+cmd", "@SUM(A1)", "-5 coffee", "Šećer - 1 kg"]
EXPORTED = ["'=1+1", "'+cmd", "'@SUM(A1)", "'-5 coffee", "Šećer - 1 kg"]


def write_statement(path: Path) -> None:
    with pymupdf.open() as document:
        page = document.new_page()
        for index, row in enumerate([("Datum", "Opis", "Iznos"), *STATEMENT]):
            for column, text in enumerate(row):
                page.insert_text((45 + 150 * column, 55 + 24 * index), text)
        for x in range(40, 491, 150):
            page.draw_line((x, 40), (x, 136))
        for y in range(40, 137, 24):
            page.draw_line((40, y), (490, y))
        document.save(path)


def main() -> None:
    if not EXE.is_file():
        sys.exit(f"{EXE} is missing. Run build_exe.bat first.")
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix="package-check-", ignore_cleanup_errors=True) as folder:
        work = Path(folder)
        write_statement(work / "statement.pdf")
        (work / "receipt.jpg").write_bytes(RECEIPT.read_bytes())
        (work / "descriptions.json").write_text(json.dumps(DESCRIPTIONS), encoding="utf-8")
        program = subprocess.Popen([EXE], env={
            **os.environ, "EXPENSE_TRACKER_DATA_DIR": str(work / "data"),
            "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": f"--remote-debugging-port={port}"})
        try:
            subprocess.run(["node", "e2e/package-check.mjs", str(port), str(work)],
                           cwd=ROOT / "desktop_ui", check=True, timeout=600)
            assert program.poll() is None, "the program ended during the check"
        finally:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(program.pid)], capture_output=True)
        answers = json.loads((work / "answers.json").read_text(encoding="utf-8"))
        book = load_workbook(work / "expenses.xlsx")

    rows = [(row["date"], row["description"], row["amount"]) for row in answers["statement"]["rows"]]
    print("statement:", rows)
    assert rows == [("2026-12-05", "LIDL BEOGRAD", 2350.4), ("2026-12-07", "IDEA 45", 1200.0)], rows
    assert answers["statement"]["counts"]["incoming"] == 1

    fields = {name: field["value"] for name, field in answers["receipt"]["fields"].items()}
    print("receipt:", fields)
    assert (fields["amount"], fields["date"], fields["description"]) == (2340.5, "2026-08-17", "Lidl"), fields

    header, *cells = book.active.iter_rows()
    column = [cell.value for cell in header].index("description")
    exported = [row[column] for row in cells]
    print("workbook:", [cell.value for cell in exported])
    assert sorted(cell.value for cell in exported) == sorted(EXPORTED)
    assert all(cell.data_type != "f" for cell in exported), "a description is a formula"
    print("The packaged program reads a statement and a receipt, and exports a workbook.")


if __name__ == "__main__":
    main()

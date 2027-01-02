"""Works with the packaged program (NJO-106, NJO-107): it reads a PDF statement and a photo of a
receipt, saves expenses and exports them as an Excel workbook, with its own code and an empty
data folder. This script makes the files and checks the results. Run build_exe.bat first.
"""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

import pymupdf
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
RECEIPT = ROOT / "tests" / "fixtures" / "receipts" / "clean-rsd-latin.jpg"
STATEMENT = [("05.12.2026", "LIDL BEOGRAD", "-2.350,40"), ("06.12.2026", "PLATA", "90.000,00"),
             ("07.12.2026", "IDEA 45", "-1.200,00")]
# Excel would run the first four as a formula, so the export puts a ' before them. The bell
# character is not allowed in a workbook. The last one stays as it is.
DESCRIPTIONS = {"=1+1": "'=1+1", "+cmd": "'+cmd", "@SUM(A1)": "'@SUM(A1)", "-5 coffee": "'-5 coffee",
                "bell\x07": "bell", "Šećer - 1 kg": "Šećer - 1 kg"}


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


def check(command: list[str]) -> None:
    """`command` starts the program: the exe, or Python with launcher.py."""
    with tempfile.TemporaryDirectory(prefix="package-check-", ignore_cleanup_errors=True) as folder:
        work = Path(folder)
        write_statement(work / "statement.pdf")
        (work / "receipt.jpg").write_bytes(RECEIPT.read_bytes())
        (work / "expenses.json").write_text(json.dumps([
            {"description": text, "amount": 1 + index, "currency": "EUR", "category": "Other"}
            for index, text in enumerate(DESCRIPTIONS)]), encoding="utf-8")
        program = subprocess.run([*command, "--work-smoke", folder], timeout=300)
        error = work / "error.txt"
        assert program.returncode == 0, error.read_text(encoding="utf-8") if error.exists() else program
        answers = json.loads((work / "answers.json").read_text(encoding="utf-8"))
        rows = list(load_workbook(work / "expenses.xlsx").active.iter_rows())

    statement = [(row["date"], row["description"], row["amount"]) for row in answers["statement"]["rows"]]
    print("statement:", statement)
    assert statement == [("2026-12-05", "LIDL BEOGRAD", 2350.4), ("2026-12-07", "IDEA 45", 1200.0)], statement
    assert answers["statement"]["counts"]["incoming"] == 1, answers["statement"]["counts"]

    # No fallback: the package has its own reader and must not need Tesseract.
    receipt = [answers["receipt"][name] for name in ("ok", "merchant", "amount", "fallback_code")]
    print("receipt:", receipt)
    assert receipt == [True, "Lidl", 2340.5, None], receipt

    column = [cell.value for cell in rows[0]].index("description")
    cells = [row[column] for row in rows[1:]]
    print("workbook:", [cell.value for cell in cells])
    assert sorted(cell.value for cell in cells) == sorted(DESCRIPTIONS.values())
    assert all(cell.data_type != "f" for cell in cells), "a description is a formula"


if __name__ == "__main__":
    exe = ROOT / "dist" / "ExpenseTracker" / "ExpenseTracker.exe"
    check([str(exe)])
    print(f"{exe.name} reads a statement and a receipt, and exports a workbook.")

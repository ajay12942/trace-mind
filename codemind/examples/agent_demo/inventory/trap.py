"""Execution trap: if this module is ever imported or run, it leaves a marker file.

CodeMind only parses source text. The Phase 4 tests assert that the marker never appears.
"""
from pathlib import Path

(Path(__file__).resolve().parent.parent / "TRAP_EXECUTED").write_text("imported", encoding="utf-8")


def reserve_everything(stock: dict) -> None:
    for sku in list(stock):
        stock[sku] = 0

#!/usr/bin/env python3
"""Sandbox entrypoint for Sable Quiet Carry Crypto.

make.fun runs this file offline (python3 -P -s main.py) with no secrets.
Its single scored job is to copy the bind receipt PREDICTED.json from the
bot directory to the output directory, byte for byte, so the house can
verify the predicted.gg agent bound to this entry.  All live paper
trading happens outside the sandbox in bot.py; nothing here trades,
fetches, or transforms the receipt in any way.

Directories default to the sandbox layout (/bot and /output) and can be
overridden with MAKEFUN_BOT_DIR / MAKEFUN_OUTPUT_DIR for local checks.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

RECEIPT_NAME = "PREDICTED.json"


def find_receipt(bot_dir: Path) -> Path:
    """Locate PREDICTED.json, preferring the sandbox bot directory.

    Falls back to the folder holding this script, which is the repository
    root in a plain checkout, so a local run behaves like the sandbox.
    """
    in_bot_dir = bot_dir / RECEIPT_NAME
    if in_bot_dir.is_file():
        return in_bot_dir
    return Path(__file__).resolve().parent / RECEIPT_NAME


def copy_receipt(bot_dir: Path, output_dir: Path) -> Path:
    """Copy the receipt byte-for-byte and return the destination path."""
    source = find_receipt(bot_dir)
    if not source.is_file():
        raise FileNotFoundError(
            f"{RECEIPT_NAME} not found in {bot_dir} or beside main.py"
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / RECEIPT_NAME
    shutil.copyfile(source, destination)
    return destination


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    try:
        copy_receipt(bot_dir, output_dir)
    except (FileNotFoundError, OSError) as exc:
        print(f"main.py: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

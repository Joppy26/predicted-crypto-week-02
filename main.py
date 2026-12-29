#!/usr/bin/env python3
"""Offline entry point that publishes the agent binding receipt.

The sandbox gives this script one narrow responsibility: place an exact
copy of PREDICTED.json in the output folder.  Trading, networking, and
credential handling all live elsewhere, so nothing of that sort happens
here and the receipt bytes pass through untouched.

Two locations are consulted, in order: the sandbox bot folder (``/bot``
unless MAKEFUN_BOT_DIR says otherwise) and, as a fallback for running
from a plain checkout, the directory containing this file.  The copy
lands in ``/output`` unless MAKEFUN_OUTPUT_DIR redirects it.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

RECEIPT_NAME = "PREDICTED.json"
_CHUNK = 65536


def _candidates(bot_dir: Path) -> tuple[Path, Path]:
    """Both places the receipt may live, most preferred first."""
    beside_script = Path(__file__).resolve().parent / RECEIPT_NAME
    return (bot_dir / RECEIPT_NAME, beside_script)


def find_receipt(bot_dir: Path) -> Path:
    """Return the first existing receipt path, or the fallback path.

    Returning the fallback even when it is missing lets the caller
    report one concrete location instead of a vague failure.
    """
    for candidate in _candidates(bot_dir):
        if candidate.is_file():
            return candidate
    return _candidates(bot_dir)[-1]


def copy_receipt(bot_dir: Path, output_dir: Path) -> Path:
    """Write an exact copy of the receipt into ``output_dir``.

    The destination folder is created (with parents) when needed.
    Bytes are streamed across in fixed-size chunks with no decoding,
    reformatting, or metadata carried over, so repeated runs always
    produce the same file.  Returns where the copy was written.
    """
    source = find_receipt(bot_dir)
    if not source.is_file():
        searched = " and ".join(str(p) for p in _candidates(bot_dir))
        raise FileNotFoundError(f"no {RECEIPT_NAME} at {searched}")

    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / RECEIPT_NAME
    with source.open("rb") as reader, destination.open("wb") as writer:
        while True:
            block = reader.read(_CHUNK)
            if not block:
                break
            writer.write(block)
    return destination


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    try:
        copy_receipt(bot_dir, output_dir)
    except OSError as problem:
        print(f"could not publish {RECEIPT_NAME}: {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

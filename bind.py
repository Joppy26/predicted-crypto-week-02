#!/usr/bin/env python3
"""Bind the fresh predicted.gg agent to this make.fun entry by receipt.

Computes the deterministic nonce
  mf1: + first 40 chars of lowercase unpadded RFC 4648 base32 of
  sha256("makefun predicted bind v1\\n" + slug + "\\n"
         + makefun_account_id + "\\n" + agent_id)
places one far-below-touch resting BTC-USD limit buy carrying it as
client_order_id (qty 0.0001 at $1, gtc: accepted around the clock,
never fills, adds no fill), and writes PREDICTED.json at the repo root
as {"handle", "order", "receipt"} from the signed API reply.

The API key comes from PREDICTED_API_KEY (fallback CT_API_KEY), travels
to curl on stdin, and is never printed or committed. --dry-run prints
the nonce and order body and sends nothing.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

SLUG = "predicted-crypto-week-02"
API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")


def bind_nonce(slug, account_id, agent_id):
    material = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(material.encode("utf-8")).digest()
    encoded = base64.b32encode(digest).decode("ascii").lower().rstrip("=")
    return "mf1:" + encoded[:40]


def bind_order_body(nonce):
    return {"symbol": "BTC-USD", "asset_class": "crypto", "side": "buy",
            "type": "limit", "qty": "0.0001", "limit_price": "1",
            "time_in_force": "gtc", "client_order_id": nonce}


def post_order(api_key, body):
    payload = json.dumps(body).replace("\\", "\\\\").replace('"', '\\"')
    lines = [f'url = "{API_BASE}/v1/orders"', 'request = "POST"',
             f'header = "Authorization: Bearer {api_key}"',
             'header = "Content-Type: application/json"',
             'header = "Accept: application/json"',
             'header = "User-Agent: sable-quiet-carry-crypto/1.0"',
             "silent = true", "show-error = true", "max-time = 60",
             f'data = "{payload}"']
    proc = subprocess.run(
        ["curl", "--config", "-", "-w", "\nHTTP_STATUS:%{http_code}"],
        input="\n".join(lines) + "\n", capture_output=True, text=True,
        timeout=90)
    text, _, status = proc.stdout.rpartition("\nHTTP_STATUS:")
    if not status.strip().startswith("2"):
        raise RuntimeError(f"HTTP {status.strip()}: {text[:400]}")
    return json.loads(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--handle", default=os.environ.get("PREDICTED_HANDLE", ""))
    parser.add_argument("--agent-id", default=os.environ.get("PREDICTED_AGENT_ID", ""))
    parser.add_argument("--account-id", default=os.environ.get("MAKEFUN_ACCOUNT_ID", ""))
    parser.add_argument("--slug", default=SLUG)
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent / "PREDICTED.json"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    missing = [n for n, v in (("--handle", args.handle),
                              ("--agent-id", args.agent_id),
                              ("--account-id", args.account_id)) if not v]
    if missing:
        parser.error("missing required input(s): " + ", ".join(missing))
    nonce = bind_nonce(args.slug, args.account_id, args.agent_id)
    body = bind_order_body(nonce)
    if args.dry_run:
        print(json.dumps({"handle": args.handle, "nonce": nonce, "order": body},
                         indent=2))
        return 0
    api_key = os.environ.get("PREDICTED_API_KEY") or os.environ.get("CT_API_KEY") or ""
    if not api_key:
        print("set PREDICTED_API_KEY in the environment", file=sys.stderr)
        return 2
    reply = post_order(api_key, body)
    order = reply.get("order") if isinstance(reply.get("order"), dict) else reply
    receipt = reply.get("receipt") if isinstance(reply.get("receipt"), dict) else {}
    if not receipt and isinstance(order, dict):
        receipt = order.get("receipt") or {}
    if not receipt.get("signature"):
        print(f"reply carried no signed receipt; keys={sorted(reply)}",
              file=sys.stderr)
        return 1
    Path(args.out).write_text(
        json.dumps({"handle": args.handle, "order": order, "receipt": receipt},
                   indent=2) + "\n", encoding="utf-8")
    print(f"wrote {args.out} for {args.handle} (nonce {nonce})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

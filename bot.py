#!/usr/bin/env python3
"""Sable Quiet Carry Crypto: live paper bot for predicted-crypto-week-02.

Runs outside the make.fun sandbox against predicted.gg paper markets.
Spot only (BTC/ETH/SOL/LINK-USD), long or flat, no leverage and therefore
no liquidation path. Scoring is MPPM(gamma=10), which punishes variance
hard, so exposure stays small: at most 2% of equity in one symbol, staged
in two tranches, entries only on a volatility-normalised EMA trend, exits
on take-profit, stop-loss, trend flip, or a maximum hold. Everything is
sold well before the 2027-01-04T21:54:00Z deadline.

Qualification: the race needs >=10 window fills. Trend round trips may
supply them; as a backstop the bot also runs spaced qualification legs
(one small buy in a flat symbol, held at least two hours, then sold,
rotating symbols, at most one qual action per hour) until its accepted
order count reaches 14. Legs are genuine held positions, never wash or
self-crossing trades.

Every race order is tagged client_order_id=mf1.<commit8>.<n> with a
monotonic counter persisted before the order is sent, so a crash can
burn a number but never reuse one. State lives outside the repo.

Environment: PREDICTED_API_KEY (or CT_API_KEY) and RACE_COMMIT8 are
required. Optional: PREDICTED_API_URL, POLL_INTERVAL_SEC (default 300),
BOT_STATE_PATH, DRY_RUN=1. Keys are read from the environment only and
never printed; they travel to curl on stdin, never in argv.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
DEADLINE_TS = datetime(2027, 1, 4, 21, 54, tzinfo=timezone.utc).timestamp()
FLATTEN_LEAD_SEC = 3 * 3600
SYMBOLS = ["BTC-USD", "ETH-USD", "SOL-USD", "LINK-USD"]
KRAKEN_PAIR = {"BTC-USD": "XBTUSD", "ETH-USD": "ETHUSD",
               "SOL-USD": "SOLUSD", "LINK-USD": "LINKUSD"}
COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$")

MAX_SYMBOL_FRAC = 0.02        # hard cap: 2% of equity in one symbol
MAX_TOTAL_FRAC = 0.06         # hard cap: 6% of equity across all symbols
TRANCHE_FRAC = 0.01           # staged entries of 1% of equity
QUAL_FRAC = 0.005             # qualification leg: 0.5% of equity
ORDER_TARGET = 14             # stop qual legs once this many accepted
QUAL_MIN_HOLD_SEC = 2 * 3600
QUAL_MIN_GAP_SEC = 3600
TRANCHE_GAP_SEC = 30 * 60
TAKE_PROFIT = 0.012
STOP_LOSS = -0.008
MAX_HOLD_SEC = 36 * 3600
SIGNAL_MIN = 0.7
REF_VOL = 0.002
HISTORY_CAP = 288
MIN_NOTIONAL = 5.0


# --- pure helpers (offline-tested) ---------------------------------------

def ema(values, span):
    alpha = 2.0 / (span + 1.0)
    out = values[0]
    for value in values[1:]:
        out = alpha * value + (1.0 - alpha) * out
    return out


def realised_vol(prices):
    if len(prices) < 3:
        return 0.0
    rets = [math.log(b / a) for a, b in zip(prices, prices[1:]) if a > 0 and b > 0]
    if len(rets) < 2:
        return 0.0
    mean = sum(rets) / len(rets)
    return math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets))


def trend_score(prices):
    """Vol-normalised fast/slow EMA spread; 0 until 24 samples exist."""
    if len(prices) < 24:
        return 0.0
    window = prices[-36:]
    slow = ema(window, 18)
    if slow <= 0:
        return 0.0
    spread = (ema(window, 6) - slow) / slow
    return spread / max(realised_vol(window), 1e-6)


def vol_scale(prices):
    """Shrink size when realised vol runs above the reference; never grow."""
    vol = realised_vol(prices[-36:])
    if vol <= REF_VOL:
        return 1.0
    return max(0.25, REF_VOL / vol)


def exit_reason(entry_price, price, held_sec, score):
    if entry_price <= 0 or price <= 0:
        return None
    pnl = price / entry_price - 1.0
    if pnl >= TAKE_PROFIT:
        return "take-profit"
    if pnl <= STOP_LOSS:
        return "stop-loss"
    if held_sec >= MAX_HOLD_SEC:
        return "max-hold"
    if score <= -SIGNAL_MIN:
        return "trend-flip"
    return None


def format_qty(qty):
    truncated = math.floor(qty * 1e8) / 1e8
    return f"{truncated:.8f}".rstrip("0").rstrip(".") or "0"


def parse_kraken(doc):
    """Map Kraken ticker result to {our_symbol: last_price}."""
    out = {}
    result = doc.get("result") if isinstance(doc, dict) else None
    if not isinstance(result, dict):
        return out
    by_pair = {v: k for k, v in KRAKEN_PAIR.items()}
    for key, val in result.items():
        cleaned = key.replace("XXBTZUSD", "XBTUSD").replace("XETHZUSD", "ETHUSD")
        symbol = by_pair.get(cleaned) or by_pair.get(key)
        if not symbol:
            continue
        try:
            price = float(val["c"][0])
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        if price > 0:
            out[symbol] = price
    return out


def parse_positions(doc):
    items = doc.get("items") if isinstance(doc, dict) else doc
    out = {}
    if not isinstance(items, list):
        return out
    for item in items:
        if not isinstance(item, dict) or "symbol" not in item:
            continue
        try:
            qty = float(item.get("qty") or item.get("quantity") or 0)
        except (TypeError, ValueError):
            qty = 0.0
        entry = item.get("avg_entry_price") or item.get("average_entry_price")
        out[str(item["symbol"])] = {
            "qty": qty,
            "avg_entry": float(entry) if entry else None,
        }
    return out


def should_flatten(now_ts):
    return now_ts >= DEADLINE_TS - FLATTEN_LEAD_SEC


def qual_due(accepted, last_qual_ts, now_ts):
    return (accepted < ORDER_TARGET
            and now_ts - last_qual_ts >= QUAL_MIN_GAP_SEC
            and not should_flatten(now_ts))


# --- state ----------------------------------------------------------------

class State:
    def __init__(self, path):
        self.path = path
        self.seq = 0
        self.accepted = 0
        self.last_qual_ts = 0.0
        self.qual_index = 0
        self.history = {}
        self.entries = {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.seq = int(raw.get("seq") or 0)
        self.accepted = int(raw.get("accepted") or 0)
        self.last_qual_ts = float(raw.get("last_qual_ts") or 0)
        self.qual_index = int(raw.get("qual_index") or 0)
        if isinstance(raw.get("history"), dict):
            self.history = {k: [float(x) for x in v][-HISTORY_CAP:]
                            for k, v in raw["history"].items() if isinstance(v, list)}
        if isinstance(raw.get("entries"), dict):
            self.entries = {k: v for k, v in raw["entries"].items()
                            if isinstance(v, dict)}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps({
            "seq": self.seq, "accepted": self.accepted,
            "last_qual_ts": self.last_qual_ts, "qual_index": self.qual_index,
            "history": self.history, "entries": self.entries,
        }), encoding="utf-8")
        tmp.replace(self.path)


# --- transport (curl: urllib dies through some egress proxies) ------------

def curl_json(method, url, api_key=None, body=None):
    lines = [f'url = "{url}"', f'request = "{method}"',
             'header = "Accept: application/json"',
             'header = "User-Agent: sable-quiet-carry-crypto/1.0"',
             "silent = true", "show-error = true", "max-time = 60"]
    if api_key:
        lines.append(f'header = "Authorization: Bearer {api_key}"')
    if body is not None:
        lines.append('header = "Content-Type: application/json"')
        payload = json.dumps(body).replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'data = "{payload}"')
    last = None
    for attempt in range(3):
        proc = subprocess.run(
            ["curl", "--config", "-", "-w", "\nHTTP_STATUS:%{http_code}"],
            input="\n".join(lines) + "\n", capture_output=True, text=True,
            timeout=90)
        text, _, status = proc.stdout.rpartition("\nHTTP_STATUS:")
        code = int(status.strip() or 0)
        if 200 <= code < 300:
            return json.loads(text) if text.strip() else {}
        last = RuntimeError(f"HTTP {code} {url}: {text[:300]}")
        if 400 <= code < 500 and code != 429:
            raise last
        time.sleep(3 * (attempt + 1))
    raise last


def fetch_prices():
    pairs = ",".join(KRAKEN_PAIR[s] for s in SYMBOLS)
    try:
        doc = curl_json("GET", f"https://api.kraken.com/0/public/Ticker?pair={pairs}")
    except Exception as exc:  # price outage: skip entries, keep managing exits
        print(f"price fetch failed: {exc}", flush=True)
        return {}
    return parse_kraken(doc)


# --- bot ------------------------------------------------------------------

class Bot:
    def __init__(self, api_key, commit8, state_path, dry_run=False):
        self.key = api_key
        self.commit8 = commit8
        self.dry_run = dry_run
        if dry_run:
            state_path = state_path.with_suffix(state_path.suffix + ".dryrun")
        self.state = State(state_path)

    def log(self, message):
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        print(f"[{stamp}] {message}", flush=True)

    def send(self, symbol, side, reason, notional=None, qty=None):
        self.state.seq += 1
        client_id = f"mf1.{self.commit8}.{self.state.seq}"
        order = {"client_order_id": client_id, "symbol": symbol,
                 "asset_class": "crypto", "side": side, "type": "market",
                 "time_in_force": "gtc"}
        if notional is not None:
            order["notional"] = f"{notional:.2f}"
        if qty is not None:
            order["qty"] = format_qty(qty)
        self.state.save()  # persist counter before sending
        size = order.get("notional") or order.get("qty")
        if self.dry_run:
            self.log(f"DRY-RUN {side} {symbol} {size} id={client_id} ({reason})")
            self.state.accepted += 1
            self.state.save()
            return True
        try:
            reply = curl_json("POST", API_BASE + "/v1/orders", self.key, order)
        except Exception as exc:
            self.log(f"order failed {client_id}: {exc}")
            return False
        status = ""
        if isinstance(reply, dict):
            status = str((reply.get("order") or {}).get("status", "accepted"))
        self.state.accepted += 1
        self.state.save()
        self.log(f"{side} {symbol} {size} id={client_id} status={status} ({reason})")
        return True

    def cycle(self, now=None):
        now = time.time() if now is None else now
        account = curl_json("GET", API_BASE + "/v1/account", self.key)
        positions = parse_positions(curl_json("GET", API_BASE + "/v1/positions", self.key))
        equity = float(account.get("equity") or 0)
        if equity <= 0:
            raise RuntimeError("account equity unavailable")
        prices = fetch_prices()
        for symbol, price in prices.items():
            hist = self.state.history.setdefault(symbol, [])
            hist.append(price)
            del hist[:-HISTORY_CAP]
        flatten = should_flatten(now)
        held_notional = sum(
            positions.get(s, {}).get("qty", 0.0) * prices.get(s, 0.0)
            for s in SYMBOLS)
        book_full = held_notional >= equity * MAX_TOTAL_FRAC

        for symbol in SYMBOLS:
            price = prices.get(symbol)
            pos = positions.get(symbol, {"qty": 0.0, "avg_entry": None})
            qty = pos["qty"]
            entry = self.state.entries.get(symbol)
            hist = self.state.history.get(symbol, [])
            score = trend_score(hist)

            if qty > 0:
                if entry is None:
                    entry = {"price": pos["avg_entry"] or price or 0,
                             "ts": now, "kind": "adopted", "tranches": 2,
                             "last_tranche_ts": now}
                    self.state.entries[symbol] = entry
                if flatten:
                    if self.send(symbol, "sell", "flatten", qty=qty):
                        self.state.entries.pop(symbol, None)
                    continue
                if price is None:
                    continue
                held = now - float(entry.get("ts", now))
                if entry.get("kind") == "qual":
                    reason = "qual-exit" if held >= QUAL_MIN_HOLD_SEC else None
                else:
                    reason = exit_reason(float(entry.get("price") or price),
                                         price, held, score)
                if reason:
                    if self.send(symbol, "sell", reason, qty=qty):
                        self.state.entries.pop(symbol, None)
                        if reason == "qual-exit":
                            self.state.last_qual_ts = now
                    continue
                # second tranche while the trend still agrees
                if (entry.get("kind") == "signal"
                        and entry.get("tranches", 1) < 2
                        and score >= SIGNAL_MIN
                        and now - float(entry.get("last_tranche_ts", 0)) >= TRANCHE_GAP_SEC
                        and qty * price < equity * MAX_SYMBOL_FRAC * 0.9):
                    notional = equity * TRANCHE_FRAC * vol_scale(hist)
                    if notional >= MIN_NOTIONAL and self.send(
                            symbol, "buy", "entry-tranche-2", notional=notional):
                        entry["tranches"] = 2
                        entry["last_tranche_ts"] = now
                continue

            # flat in this symbol
            self.state.entries.pop(symbol, None)
            if flatten or price is None or book_full:
                continue
            if score >= SIGNAL_MIN and len(hist) >= 24:
                notional = equity * TRANCHE_FRAC * vol_scale(hist)
                if notional >= MIN_NOTIONAL and self.send(
                        symbol, "buy", f"entry-tranche-1 score={score:.2f}",
                        notional=notional):
                    self.state.entries[symbol] = {
                        "price": price, "ts": now, "kind": "signal",
                        "tranches": 1, "last_tranche_ts": now}
                continue
            if qual_due(self.state.accepted, self.state.last_qual_ts, now):
                # rotate: only the symbol whose turn it is may open a qual leg
                turn = SYMBOLS[self.state.qual_index % len(SYMBOLS)]
                if symbol == turn:
                    notional = equity * QUAL_FRAC
                    if self.send(symbol, "buy", "qual-entry", notional=notional):
                        self.state.entries[symbol] = {
                            "price": price, "ts": now, "kind": "qual",
                            "tranches": 1, "last_tranche_ts": now}
                        self.state.last_qual_ts = now
                        self.state.qual_index += 1

        self.state.save()
        held = {s: round(p["qty"], 8) for s, p in positions.items() if p["qty"]}
        self.log(f"tick equity={equity:.2f} accepted={self.state.accepted} "
                 f"positions={held} flatten={flatten}")

    def run(self, once=False, flatten_now=False):
        self.log(f"starting commit8={self.commit8} symbols={','.join(SYMBOLS)} "
                 f"dry_run={self.dry_run}")
        while True:
            try:
                if flatten_now:
                    positions = parse_positions(
                        curl_json("GET", API_BASE + "/v1/positions", self.key))
                    for symbol, pos in positions.items():
                        if pos["qty"] > 0 and symbol in SYMBOLS:
                            self.send(symbol, "sell", "manual-flatten",
                                      qty=pos["qty"])
                    return 0
                self.cycle()
            except Exception as exc:
                self.log(f"cycle error: {exc}")
                if once:
                    return 1
            if once or time.time() >= DEADLINE_TS:
                return 0
            poll = int(os.environ.get("POLL_INTERVAL_SEC", "300") or 300)
            time.sleep(max(60, poll))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--flatten", action="store_true")
    args = parser.parse_args(argv)
    api_key = os.environ.get("PREDICTED_API_KEY") or os.environ.get("CT_API_KEY") or ""
    commit8 = (os.environ.get("RACE_COMMIT8") or "").strip().lower()
    if not api_key:
        print("set PREDICTED_API_KEY in the environment", file=sys.stderr)
        return 2
    if not COMMIT8_RE.match(commit8):
        print("RACE_COMMIT8 must be 8 hex chars of the submitted commit",
              file=sys.stderr)
        return 2
    state_path = Path(os.environ.get("BOT_STATE_PATH")
                      or Path.home() / ".predicted" / "predicted-crypto-week-02-state.json")
    bot = Bot(api_key, commit8, state_path,
              dry_run=args.dry_run or os.environ.get("DRY_RUN") == "1")
    return bot.run(once=args.once, flatten_now=args.flatten)


if __name__ == "__main__":
    raise SystemExit(main())

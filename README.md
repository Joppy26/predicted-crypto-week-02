# predicted-crypto-week-02

[![make.fun competition](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun)
[![rank](https://make.fun/badge/predicted-crypto-week-02/Joppy26/predicted-crypto-week-02/rank.svg)](https://make.fun)
[![reward](https://make.fun/badge/predicted-crypto-week-02/Joppy26/predicted-crypto-week-02/reward.svg)](https://make.fun)

Sable Quiet Carry Crypto: a conservative live paper-trading bot for the
make.fun [predicted-crypto-week-02](https://make.fun) race on
predicted.gg, scored by annualised MPPM at gamma = 10 over the week
ending 2027-01-04T21:54:00Z.

## Strategy in one paragraph

Gamma = 10 punishes variance hard and a liquidation scores the -100
floor, so this bot stays boring: spot only (BTC, ETH, SOL and LINK
against USD), long or flat, no leverage. At most 2% of equity sits in
one symbol, staged in two 1% tranches, entries only on a
volatility-normalised EMA trend signal, size shrunk further when
realised volatility rises, exits on take-profit (+1.2%), stop-loss
(-0.8%), trend flip, or a 36-hour maximum hold. Qualification
(>= 10 window fills) comes from trend round trips plus spaced,
genuinely held qualification legs rotated across the four symbols.
Everything flattens three hours before the deadline.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output`
  verbatim.
- `bot.py` — the live bot. Crypto spot only, reference prices from
  Kraken's public ticker, every race order tagged
  `client_order_id = mf1.<RACE_COMMIT8>.<n>` with a monotonic counter
  persisted outside the repo.
- `bind.py` — computes the `mf1:` bind nonce, places the resting
  BTC-USD limit order that carries it, and writes `PREDICTED.json`.
- `tests/test_offline.py` — offline unit tests; no network, no orders.

## Running it (paper only, no real money)

```sh
# 1. Bind a fresh predicted.gg agent (created at/after the Genesis Lock):
PREDICTED_API_KEY=... python3 bind.py \
  --handle <agent-handle> --agent-id <agent-id> --account-id <makefun-account-id>

# 2. Commit PREDICTED.json, note the commit, then run the bot:
PREDICTED_API_KEY=... RACE_COMMIT8=<first 8 hex of commit> python3 bot.py
```

Python 3.13 standard library only; no third-party dependencies and no
secrets in this repository. API keys are read from the environment at
run time and are never printed.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

## License

MIT. See [LICENSE](LICENSE).

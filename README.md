# SolGuard EV — Solana Micro-Capital Net-EV & Hidden-Fee Guard

Zero-dependency Python `Decimal` pre-sign gate for micro-capital Solana trading (`$10–$50 USDC`), built for **Superteam Vietnam — Build Station: Winter Challenge | Race Updates**.

## Why We Built This

When running small-notional Solana arbitrage or liquidity strategies (`$10–$50 USDC`), surface AMM quotes routinely look profitable (`+0.80%` spread, `+$0.14` after surface slippage) — yet realize a net loss (`-$0.21`) once signed on-chain.

`SolGuard EV` stops negative-EV fee traps **before signing** by accounting for three Solana-specific hidden cost layers:
1. **Dynamic Compute Unit Priority Fees + Base Signatures** — queried live via **account-scoped** `getRecentPrioritizationFees([USDC_MINT, JUPITER_V6])` (avoiding the empty-array `[] -> 0` RPC trap).
2. **SPL Associated Token Account (ATA) Rent Lock (165 bytes)** — queried dynamically via `getMinimumBalanceForRentExemption(165)` rather than hardcoded stale constants, with explicit support for reused ATAs or in-flow `CloseAccount` reclamation.
3. **Two-Way Multi-Hop Route Drag & Execution Buffer** — exact `decimal.Decimal` arithmetic with zero binary float drift.

## Quick Start (Zero Third-Party Dependencies)

Requires Python 3.10+ (tested on Python 3.12.3).

```bash
# 1. Run the 12-case unit test suite
python3 -m unittest discover -s tests -v

# 2. Run the Before/After 6-trade micro-capital replay
python3 experiments/naive_vs_guarded.py

# 3. Run the canonical BLOCKED vs PASSED demo & export dark-terminal HTML dashboard
python3 -m solguard_ev demo --export-html dashboard/preview.html

# 4. Run a live Solana Mainnet RPC check (with automatic offline benchmark fallback)
python3 -m solguard_ev check \
  --label 'Live Mainnet $20 New-ATA Check' \
  --notional 20 \
  --gross-edge-bps 80 \
  --live-rpc
```

## Project Layout

- `solguard_ev/core.py` — Exact `Decimal` Net-EV Gate, v0.1 naive comparator, machine-readable reason codes (`ATA_RENT_AND_PRIORITY_FEE_EXCEED_EDGE`, `PRIORITY_FEE_EXCEEDS_EDGE`, `MULTIHOP_DRAG_EXCEEDS_EDGE`, `NET_EV_POSITIVE_CLEARS_FLOOR`).
- `solguard_ev/rpc.py` — Live Solana Mainnet JSON-RPC client (`getSlot`, `getMinimumBalanceForRentExemption(165)`, account-scoped `getRecentPrioritizationFees`) with deterministic offline fallback.
- `solguard_ev/cli.py` — CLI supporting `check`, `demo`, `--live-rpc`, `--export-html`, and `--json`.
- `solguard_ev/report.py` — Self-contained dark-terminal HTML diagnostic panel (`dashboard/preview.html`).
- `experiments/naive_vs_guarded.py` — 6-trade micro-capital before/after replay (`+$0.02` v0.1 Naive vs `+$0.62` SolGuard EV).
- `tests/test_solguard.py` — 12 unit tests covering ATA rent locks, priority fee spikes, multi-hop drag, `CloseAccount` waiver, min-EV floor, `Decimal` precision, RPC parsing/fallback, and CLI/HTML round-trip.
- `dashboard/preview.html` — Pre-rendered dark-terminal HTML diagnostic report from the canonical demo.

## License

MIT — see [LICENSE](LICENSE).

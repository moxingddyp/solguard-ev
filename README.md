# SolGuard EV — Solana Micro-Capital Net-EV, Jito/MEV & Drawdown Guard

Zero-dependency Python `Decimal` pre-sign gate and execution diagnostic console for micro-capital Solana trading (`$10–$50 USDC`), built for **Superteam Vietnam — Build Station: Winter Challenge | Race Updates**.

## Why We Built This

When running small-notional Solana arbitrage or rebalancing bots (`$10–$50 USDC`), surface AMM quotes routinely look profitable (`+0.80%` spread, `+$0.14` after surface slippage) — yet realize a net loss (`-$0.21`) once signed on-chain.

`SolGuard EV v0.2` enforces pre-sign profitability and bankroll protection across five Solana-specific cost and risk layers:
1. **Dynamic Compute Unit Priority Fees + Base Signatures** — queried live via **account-scoped** `getRecentPrioritizationFees([USDC_MINT, JUPITER_V6])` (avoiding the empty-array `[] -> 0` RPC trap).
2. **SPL Associated Token Account (ATA) Rent Lock (165 bytes)** — queried dynamically via `getMinimumBalanceForRentExemption(165)` rather than hardcoded stale constants, with explicit support for reused ATAs or in-flow `CloseAccount` reclamation.
3. **Two-Way Multi-Hop Route Drag & Execution Buffer** — exact `decimal.Decimal` arithmetic with zero binary float drift.
4. **Jito Bundle Tip & Slippage-vs-MEV Sandwich Break-Even Gate (`v0.2`)** — computes exact Jito break-even notional (`tip_usd / mev_rate`), blocks Jito over-tips on micro sizes (`-$0.12` on `$20` with `1.5M` lamport tip), blocks unprotected wide-slippage MEV traps (`-$0.03`), and automatically selects `jito_bundle` when avoided MEV exceeds the bundle tip (`+$0.1350` MEV saved on `$45`).
5. **Jupiter v6 Quote JSON Parser & Session Drawdown Circuit Breaker (`v0.2`)** — ingests raw Jupiter `/quote` JSON (`routePlan` hops, `priceImpactPct`, `slippageBps`, scaled CU budget) and halts bot execution automatically when session drawdown (`$2.50` / `10%`) or consecutive loss limits breach.

## Quick Start (Zero Third-Party Dependencies)

Requires Python 3.10+ (tested on Python 3.12.3).

```bash
# 1. Run the 24-case unit test suite
python3 -m unittest discover -s tests -v

# 2. Run the Before/After 12-trade micro-capital replay & drawdown stress test
python3 experiments/naive_vs_guarded.py

# 3. Export the v0.2 4-case dark-terminal HTML diagnostic console
python3 -m solguard_ev demo --full --export-html dashboard/preview.html

# 4. Audit a raw Jupiter v6 quote JSON directly with auto Jito/MEV routing
python3 -m solguard_ev check \
  --jupiter-quote examples/jupiter_v6_quote_sample.json \
  --gross-edge-bps 60 \
  --jito-tip-lamports 250000 \
  --route-mode auto \
  --json

# 5. Run the Session Drawdown Circuit Breaker simulation
python3 -m solguard_ev session --stress-losses --json

# 6. Run a live Solana Mainnet RPC check (with automatic offline benchmark fallback)
python3 -m solguard_ev check \
  --label 'Live Mainnet $20 New-ATA Check' \
  --notional 20 \
  --gross-edge-bps 80 \
  --live-rpc
```

## Verified v0.2 Benchmarks

- **Unit Tests:** `24/24` passing in standard-library `unittest` (zero external packages).
- **12-Trade Micro-Capital Replay:** v0.1 Naive Bot executed `12/12` and realized `+$0.39`; SolGuard EV v0.2 blocked `8` fee/MEV traps, saved `$0.2040` in sandwich MEV, and lifted realized PnL to `+$1.24` (`+$0.85` net improvement).
- **Drawdown Circuit Breaker Stress Replay:** On a `$50.00` bankroll (`$2.50` max drawdown), two adverse fills (`-$1.40`, `-$1.35`) tripped `SESSION_MAX_DRAWDOWN_USD_BREACHED` and halted trade #3 automatically, protecting `$47.25` remaining equity.

## Project Layout

- `solguard_ev/core.py` — Exact `Decimal` Net-EV Gate, Jito break-even & auto-route selector, and machine-readable reason codes (`ATA_RENT_AND_PRIORITY_FEE_EXCEED_EDGE`, `JITO_TIP_EXCEEDS_EDGE`, `MEV_SANDWICH_RISK_EXCEEDS_EDGE`, `JITO_ROUTE_SELECTED_SAVES_MEV`, `NET_EV_POSITIVE_CLEARS_FLOOR`).
- `solguard_ev/jupiter.py` — Jupiter v6 `/quote` JSON parser (`parse_jupiter_v6_quote`, `load_jupiter_v6_quote_file`).
- `solguard_ev/session.py` — Multi-trade `SessionDrawdownGuard` & `SessionConfig` circuit breaker.
- `solguard_ev/rpc.py` — Live Solana Mainnet JSON-RPC client (`getSlot`, `getMinimumBalanceForRentExemption(165)`, account-scoped `getRecentPrioritizationFees`) with deterministic offline fallback.
- `solguard_ev/cli.py` — CLI supporting `check` (with `--jupiter-quote` and `--route-mode`), `demo --full`, `session`, `--live-rpc`, `--export-html`, and `--json`.
- `solguard_ev/report.py` — Self-contained dark-terminal HTML diagnostic panel (`dashboard/preview.html`).
- `experiments/naive_vs_guarded.py` — 12-trade micro-capital before/after replay (`+$0.39` v0.1 Naive vs `+$1.24` SolGuard EV v0.2) + drawdown circuit breaker stress test.
- `examples/jupiter_v6_quote_sample.json` — Sample 3-hop USDC -> WIF Jupiter v6 quote fixture.
- `tests/test_solguard.py` — 24 unit tests covering ATA rent locks, priority fee spikes, multi-hop drag, Jito over-tip, MEV sandwich risk, auto-route break-even, Jupiter v6 parsing, drawdown circuit breaker, RPC parsing/fallback, and CLI/HTML round-trip.
- `dashboard/preview.html` — Pre-rendered dark-terminal HTML diagnostic console (4 flagship scenarios + circuit breaker state).

## License

MIT — see [LICENSE](LICENSE).

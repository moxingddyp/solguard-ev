"""Before/After experiment: v0.1 Naive Float Quoter vs SolGuard EV Pre-Sign Gate.

Runs a 6-trade micro-capital replay ($10-$50 USDC) and prints exact realized PnL under:
  1) v0.1 Naive Float Quoter (executes every surface-positive spread)
  2) SolGuard EV Pre-Sign Gate (blocks hidden-fee traps before signing)
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from solguard_ev.core import (
    DEFAULT_BENCHMARK_SNAPSHOT,
    TradeQuoteInput,
    evaluate_trade,
    fmt_usd,
    naive_float_quote_usd,
)


SCENARIOS: tuple[TradeQuoteInput, ...] = (
    TradeQuoteInput("T1: $20 New-Mint Meme Arb (1 new ATA)", Decimal("20"), Decimal("80"), Decimal("10"), Decimal("18"), new_ata_count=1),
    TradeQuoteInput("T2: $15 Long-Tail Pool Arb (1 new ATA)", Decimal("15"), Decimal("95"), Decimal("15"), Decimal("20"), new_ata_count=1),
    TradeQuoteInput("T3: $35 Two-Hop New LST (1 new ATA)", Decimal("35"), Decimal("75"), Decimal("12"), Decimal("18"), new_ata_count=1),
    TradeQuoteInput("T4: $50 SOL/USDC Dislocation (reused ATA)", Decimal("50"), Decimal("110"), Decimal("15"), Decimal("15"), Decimal("3"), compute_units_per_tx=100_000, new_ata_count=0),
    TradeQuoteInput("T5: $25 Congested Thin Spread (reused ATA)", Decimal("25"), Decimal("28"), Decimal("12"), Decimal("18"), compute_units_per_tx=250_000, new_ata_count=0),
    TradeQuoteInput("T6: $40 JUP/USDC Rebalance (reused ATA)", Decimal("40"), Decimal("90"), Decimal("12"), Decimal("14"), Decimal("2"), compute_units_per_tx=120_000, new_ata_count=0),
)


def run_experiment() -> dict[str, Decimal | int]:
    naive_realized = Decimal("0")
    guarded_realized = Decimal("0")
    naive_executed = 0
    guarded_executed = 0
    blocked_traps = 0

    print("SolGuard EV — Before/After Micro-Capital Replay (6 Solana Trades)")
    print("=" * 94)
    print(f"{'Scenario':<42} | {'v0.1 Naive':>10} | {'True Net-EV':>11} | {'SolGuard Gate':<10}")
    print("-" * 94)

    for quote in SCENARIOS:
        naive_est = naive_float_quote_usd(float(quote.notional_usd), float(quote.gross_edge_bps), float(quote.surface_slippage_bps))
        res = evaluate_trade(quote, DEFAULT_BENCHMARK_SNAPSHOT)

        if naive_est > 0:
            naive_executed += 1
            naive_realized += res.true_net_ev_usd
        if res.decision == "PASSED":
            guarded_executed += 1
            guarded_realized += res.true_net_ev_usd
        elif res.true_net_ev_usd < 0:
            blocked_traps += 1

        print(f"{quote.label:<42} | {f'+${naive_est:.2f}':>10} | {fmt_usd(res.true_net_ev_usd):>11} | {res.decision:<10}")

    print("-" * 94)
    print(f"v0.1 Naive Bot  : executed={naive_executed}/6 | Realized PnL = {fmt_usd(naive_realized)}  (bleeds on hidden fees!)")
    print(f"SolGuard EV Gate: executed={guarded_executed}/6 | Realized PnL = {fmt_usd(guarded_realized)}  (blocked {blocked_traps} fee traps)")
    print(f"Net Improvement : {fmt_usd(guarded_realized - naive_realized)} saved/gained across 6 micro-trades")
    return {
        "naive_realized": naive_realized,
        "guarded_realized": guarded_realized,
        "blocked_traps": blocked_traps,
        "guarded_executed": guarded_executed,
    }


if __name__ == "__main__":
    run_experiment()

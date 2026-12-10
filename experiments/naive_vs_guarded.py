"""Before/After experiment: v0.1 Naive Float Quoter vs SolGuard EV v0.2 Pre-Sign Gate.

Runs a 12-trade micro-capital replay ($15-$50 USDC) covering ATA rent traps,
congestion spikes, Jito over-tip traps, public MEV sandwich traps, Jupiter v6
multi-hop quotes, and Auto-Jito MEV routing, plus a Session Drawdown Circuit
Breaker stress simulation.
"""

from __future__ import annotations

import json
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
from solguard_ev.jupiter import load_jupiter_v6_quote_file, parse_jupiter_v6_quote
from solguard_ev.session import SessionConfig, SessionDrawdownGuard


def build_v2_scenarios() -> tuple[TradeQuoteInput, ...]:
    """Build all 12 deterministic Solana micro-capital scenarios."""
    jup_3hop_quote, _ = load_jupiter_v6_quote_file(
        ROOT / "examples" / "jupiter_v6_quote_sample.json",
        label="T10: $25 Jup v6 3-Hop Quote (MEV+Drag)",
        gross_edge_bps=Decimal("60"),
        jito_tip_lamports=250_000,
        route_mode="auto",
        new_ata_count=0,
    )
    jup_2hop_payload = {
        "inputMint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
        "inAmount": "40000000",
        "outputMint": "So11111111111111111111111111111111111111112",
        "outAmount": "266666667",
        "slippageBps": 60,
        "priceImpactPct": "0.0010",
        "routePlan": [
            {"swapInfo": {"label": "Whirlpool"}, "percent": 100},
            {"swapInfo": {"label": "Raydium CLMM"}, "percent": 100},
        ],
    }
    jup_2hop_quote, _ = parse_jupiter_v6_quote(
        jup_2hop_payload,
        label="T11: $40 Jup v6 2-Hop Rebalance (Auto-Jito)",
        gross_edge_bps=Decimal("115"),
        jito_tip_lamports=100_000,
        route_mode="auto",
        new_ata_count=0,
    )

    return (
        TradeQuoteInput("T1: $20 New-Mint Meme Arb (1 new ATA)", Decimal("20"), Decimal("80"), Decimal("10"), Decimal("18"), new_ata_count=1),
        TradeQuoteInput("T2: $15 Long-Tail Pool Arb (1 new ATA)", Decimal("15"), Decimal("95"), Decimal("15"), Decimal("20"), new_ata_count=1),
        TradeQuoteInput("T3: $35 Two-Hop New LST (1 new ATA)", Decimal("35"), Decimal("75"), Decimal("12"), Decimal("18"), new_ata_count=1),
        TradeQuoteInput("T4: $50 SOL/USDC Dislocation (reused ATA)", Decimal("50"), Decimal("110"), Decimal("15"), Decimal("15"), Decimal("3"), compute_units_per_tx=100_000, new_ata_count=0),
        TradeQuoteInput("T5: $25 Congested Thin Spread (reused ATA)", Decimal("25"), Decimal("28"), Decimal("12"), Decimal("18"), compute_units_per_tx=250_000, new_ata_count=0),
        TradeQuoteInput("T6: $40 JUP/USDC Rebalance (reused ATA)", Decimal("40"), Decimal("90"), Decimal("12"), Decimal("14"), Decimal("2"), compute_units_per_tx=120_000, new_ata_count=0),
        TradeQuoteInput("T7: $20 Jito Over-Tip Trap (1.5M lamports)", Decimal("20"), Decimal("80"), Decimal("10"), Decimal("14"), compute_units_per_tx=200_000, new_ata_count=0, jito_tip_lamports=1_500_000, mev_exposure_bps=Decimal("20"), route_mode="jito_bundle"),
        TradeQuoteInput("T8: $30 Public MEV Sandwich Trap", Decimal("30"), Decimal("65"), Decimal("15"), Decimal("16"), compute_units_per_tx=180_000, new_ata_count=0, jito_tip_lamports=0, mev_exposure_bps=Decimal("42"), route_mode="standard"),
        TradeQuoteInput("T9: $45 Auto-Jito MEV Saver (reused ATA)", Decimal("45"), Decimal("95"), Decimal("12"), Decimal("14"), Decimal("2"), compute_units_per_tx=120_000, new_ata_count=0, jito_tip_lamports=150_000, mev_exposure_bps=Decimal("35"), route_mode="auto"),
        jup_3hop_quote,
        jup_2hop_quote,
        TradeQuoteInput("T12: $35 High Jito Tip Congestion Trap", Decimal("35"), Decimal("95"), Decimal("15"), Decimal("16"), compute_units_per_tx=220_000, new_ata_count=0, jito_tip_lamports=2_000_000, mev_exposure_bps=Decimal("18"), route_mode="jito_bundle"),
    )


def run_experiment() -> dict[str, Decimal | int | dict[str, object]]:
    scenarios = build_v2_scenarios()
    naive_realized = Decimal("0")
    guarded_realized = Decimal("0")
    naive_executed = 0
    guarded_executed = 0
    blocked_traps = 0
    mev_saved_total = Decimal("0")

    print("SolGuard EV v0.2 — Before/After Micro-Capital Replay (12 Solana Trades)")
    print("=" * 108)
    print(f"{'Scenario':<46} | {'v0.1 Naive':>10} | {'True Net-EV':>11} | {'Route':<11} | {'Gate':<8}")
    print("-" * 108)

    for quote in scenarios:
        naive_est = naive_float_quote_usd(
            float(quote.notional_usd),
            float(quote.gross_edge_bps),
            float(quote.surface_slippage_bps),
        )
        res = evaluate_trade(quote, DEFAULT_BENCHMARK_SNAPSHOT)

        if naive_est > 0:
            naive_executed += 1
            naive_realized += res.true_net_ev_usd
        if res.decision == "PASSED":
            guarded_executed += 1
            guarded_realized += res.true_net_ev_usd
            mev_saved_total += res.mev_savings_usd
        elif res.true_net_ev_usd < 0:
            blocked_traps += 1

        print(
            f"{quote.label:<46} | {f'+${naive_est:.2f}':>10} | {fmt_usd(res.true_net_ev_usd):>11} | "
            f"{res.selected_route:<11} | {res.decision:<8}"
        )

    print("-" * 108)
    print(f"v0.1 Naive Bot    : executed={naive_executed}/{len(scenarios)} | Realized PnL = {fmt_usd(naive_realized)}  (bleeds on hidden fees + MEV!)")
    print(f"SolGuard EV v0.2  : executed={guarded_executed}/{len(scenarios)} | Realized PnL = {fmt_usd(guarded_realized)}  (blocked {blocked_traps} fee/MEV traps, MEV saved=${mev_saved_total:.4f})")
    print(f"Net Improvement   : {fmt_usd(guarded_realized - naive_realized)} saved/gained across {len(scenarios)} micro-trades")

    # Stress simulation: Session Drawdown Circuit Breaker ($50 bankroll, $2.50 max drawdown, 2 consecutive losses)
    guard = SessionDrawdownGuard(
        SessionConfig(
            starting_bankroll_usd=Decimal("50.00"),
            max_drawdown_usd=Decimal("2.50"),
            max_consecutive_losses=2,
        )
    )
    stress_steps = (
        (scenarios[3], Decimal("-1.40")),
        (scenarios[8], Decimal("-1.35")),
        (scenarios[10], None),
    )
    print("\nSession Drawdown Circuit Breaker Stress Test ($50.00 Bankroll, Max DD $2.50)")
    print("-" * 108)
    for quote, override in stress_steps:
        rec = guard.evaluate_and_step(quote, DEFAULT_BENCHMARK_SNAPSHOT, realized_pnl_override=override)
        print(
            f"  Step #{rec.index}: {rec.label:<44} | {rec.gate_decision:<7} | "
            f"pnl={fmt_usd(rec.realized_pnl_usd)} | equity=${rec.equity_after_usd:.2f} | "
            f"dd=${rec.drawdown_usd:.2f} | {', '.join(rec.reason_codes)}"
        )

    sess_sum = guard.summary()
    print(
        f"Circuit Breaker Result: halted={sess_sum['halted']} ({sess_sum['halt_reason']}) | "
        f"Protected Equity=${sess_sum['ending_equity_usd']}"
    )

    return {
        "total_trades": len(scenarios),
        "naive_executed": naive_executed,
        "naive_realized": naive_realized,
        "guarded_realized": guarded_realized,
        "blocked_traps": blocked_traps,
        "guarded_executed": guarded_executed,
        "mev_saved_total": mev_saved_total,
        "session_stress_summary": sess_sum,
    }


if __name__ == "__main__":
    run_experiment()

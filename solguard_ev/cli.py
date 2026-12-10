"""CLI entry point for SolGuard EV."""

from __future__ import annotations

import argparse
import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Sequence

from .core import (
    DEFAULT_BENCHMARK_SNAPSHOT,
    VALID_ROUTE_MODES,
    NetworkFeeSnapshot,
    SolGuardResult,
    TradeQuoteInput,
    evaluate_trade,
    fmt_usd,
)
from .jupiter import load_jupiter_v6_quote_file
from .report import write_dashboard_html
from .rpc import DEFAULT_DEFI_ACCOUNTS, MAINNET_RPC_URL, fetch_mainnet_snapshot
from .session import SessionConfig, SessionDrawdownGuard


def build_demo_quotes() -> tuple[TradeQuoteInput, TradeQuoteInput]:
    """Return the canonical BLOCKED ($20 new-ATA) and PASSED ($50 reused-ATA) cases."""
    blocked_case = TradeQuoteInput(
        label="Case A: $20 Micro-Arb (New SPL Token ATA)",
        notional_usd=Decimal("20.00"),
        gross_edge_bps=Decimal("80"),
        surface_slippage_bps=Decimal("10"),
        multihop_drag_bps=Decimal("18"),
        risk_buffer_bps=Decimal("0"),
        compute_units_per_tx=200_000,
        tx_count=2,
        new_ata_count=1,
    )
    passed_case = TradeQuoteInput(
        label="Case B: $50 Dislocation (Existing ATA)",
        notional_usd=Decimal("50.00"),
        gross_edge_bps=Decimal("110"),
        surface_slippage_bps=Decimal("15"),
        multihop_drag_bps=Decimal("15"),
        risk_buffer_bps=Decimal("3"),
        compute_units_per_tx=100_000,
        tx_count=2,
        new_ata_count=0,
    )
    return blocked_case, passed_case


def build_full_demo_quotes() -> tuple[TradeQuoteInput, ...]:
    """Return all four v0.2 showcase cases including Jito over-tip and Auto-Jito MEV saver."""
    blocked_case, passed_case = build_demo_quotes()
    jito_overtip = TradeQuoteInput(
        label="Case C: $20 Jito Over-Tip Trap (1.5M lamports)",
        notional_usd=Decimal("20.00"),
        gross_edge_bps=Decimal("80"),
        surface_slippage_bps=Decimal("10"),
        multihop_drag_bps=Decimal("14"),
        risk_buffer_bps=Decimal("0"),
        compute_units_per_tx=200_000,
        tx_count=2,
        new_ata_count=0,
        jito_tip_lamports=1_500_000,
        mev_exposure_bps=Decimal("20"),
        route_mode="jito_bundle",
    )
    jito_auto_saver = TradeQuoteInput(
        label="Case D: $45 Auto-Jito MEV Saver (Reused ATA)",
        notional_usd=Decimal("45.00"),
        gross_edge_bps=Decimal("95"),
        surface_slippage_bps=Decimal("12"),
        multihop_drag_bps=Decimal("14"),
        risk_buffer_bps=Decimal("2"),
        compute_units_per_tx=120_000,
        tx_count=2,
        new_ata_count=0,
        jito_tip_lamports=150_000,
        mev_exposure_bps=Decimal("35"),
        route_mode="auto",
    )
    return blocked_case, passed_case, jito_overtip, jito_auto_saver


def _print_result(res: SolGuardResult) -> None:
    print(f"=== {res.label} ===")
    print(f"  Snapshot       : {res.snapshot.source} | slot={res.snapshot.slot} | SOL=${res.snapshot.sol_price_usd}")
    print(f"  ATA Rent (165B): {res.snapshot.ata_rent_lamports:,} lamports | Priority={res.snapshot.priority_fee_microlamports_per_cu:,} uL/CU")
    print(f"  Naive v0.1     : {fmt_usd(res.naive_quote_usd)}  (gross {fmt_usd(res.gross_edge_usd)} - surface slip ${res.surface_slippage_usd:.4f})")
    print(
        f"  Hidden Costs   : -${res.total_hidden_cost_usd:.4f}  "
        f"(base=${res.base_fee_usd:.4f}, prio=${res.priority_fee_usd:.4f}, ata=${res.ata_rent_usd:.4f}, "
        f"hop=${res.multihop_drag_usd:.4f}, buf=${res.risk_buffer_usd:.4f}, "
        f"jito=${res.jito_tip_usd:.4f}, mev=${res.mev_risk_usd:.4f})"
    )
    if res.jito_tip_usd > 0 or res.mev_risk_usd > 0 or res.jito_breakeven_notional_usd is not None:
        be_str = f"${res.jito_breakeven_notional_usd:.2f}" if res.jito_breakeven_notional_usd is not None else "n/a"
        print(
            f"  MEV / Jito Gate: route={res.selected_route} | jito_breakeven_notional={be_str} | "
            f"mev_saved=${res.mev_savings_usd:.4f}"
        )
    print(f"  True Net-EV    : {fmt_usd(res.true_net_ev_usd)} ({res.net_ev_bps:+.1f} bps)")
    print(f"  Decision       : [{res.decision}] {', '.join(res.reason_codes)}")


def _resolve_snapshot(args: argparse.Namespace) -> NetworkFeeSnapshot:
    sol_price = Decimal(str(args.sol_price))
    if args.live_rpc:
        return fetch_mainnet_snapshot(
            endpoint=args.rpc_url,
            sol_price_usd=sol_price,
            accounts=DEFAULT_DEFI_ACCOUNTS,
            percentile=args.priority_percentile,
        )
    return NetworkFeeSnapshot(
        source=DEFAULT_BENCHMARK_SNAPSHOT.source,
        slot=DEFAULT_BENCHMARK_SNAPSHOT.slot,
        sol_price_usd=sol_price,
        ata_rent_lamports=(
            args.ata_rent_lamports
            if args.ata_rent_lamports is not None
            else DEFAULT_BENCHMARK_SNAPSHOT.ata_rent_lamports
        ),
        priority_fee_microlamports_per_cu=(
            args.priority_fee
            if args.priority_fee is not None
            else DEFAULT_BENCHMARK_SNAPSHOT.priority_fee_microlamports_per_cu
        ),
        scoped_accounts=DEFAULT_DEFI_ACCOUNTS,
        live_rpc=False,
    )


def _add_shared_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--live-rpc", action="store_true", help="Query live Solana Mainnet JSON-RPC with deterministic fallback")
    parser.add_argument("--rpc-url", default=MAINNET_RPC_URL, help="Solana JSON-RPC endpoint")
    parser.add_argument("--sol-price", default="150.00", help="SOL/USD reference price")
    parser.add_argument("--priority-percentile", type=float, default=0.90, help="Priority fee percentile when querying live RPC")
    parser.add_argument("--priority-fee", type=int, default=None, help="Override priority fee (micro-lamports/CU) in offline mode")
    parser.add_argument("--ata-rent-lamports", type=int, default=None, help="Override ATA rent exemption lamports in offline mode")
    parser.add_argument("--export-html", default=None, help="Write dark-terminal HTML diagnostic panel to path")
    parser.add_argument("--json", action="store_true", help="Emit JSON instead of human-readable report")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="solguard_ev", description="SolGuard EV — Solana Micro-Capital Net-EV Pre-Sign Gate")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Evaluate a single micro-capital trade before signing")
    p_check.add_argument("--label", default=None, help="Human-readable scenario label")
    p_check.add_argument("--notional", default=None, help="Notional size in USDC (optional when --jupiter-quote is given)")
    p_check.add_argument("--gross-edge-bps", required=True, help="Gross spread edge in bps (e.g. 80 for 0.80%%)")
    p_check.add_argument("--surface-slip-bps", default="10", help="Surface AMM slippage in bps")
    p_check.add_argument("--multihop-drag-bps", default="18", help="Extra multi-hop / round-trip drag in bps")
    p_check.add_argument("--risk-buffer-bps", default="0", help="Optional execution buffer in bps")
    p_check.add_argument("--cu-limit", type=int, default=200_000, help="Compute units per transaction")
    p_check.add_argument("--tx-count", type=int, default=2, help="Number of transactions in round-trip")
    p_check.add_argument("--new-atas", type=int, default=1, help="New SPL Associated Token Accounts created")
    p_check.add_argument("--ata-reclaimable", action="store_true", help="Waive ATA rent if account is closed in-flow")
    p_check.add_argument("--min-net-ev", default="0.01", help="Minimum Net-EV floor in USD")
    p_check.add_argument("--jito-tip-lamports", type=int, default=0, help="Optional Jito bundle tip in lamports")
    p_check.add_argument("--mev-exposure-bps", default="0", help="Estimated public-mempool sandwich MEV exposure in bps")
    p_check.add_argument("--route-mode", choices=VALID_ROUTE_MODES, default="standard", help="Routing policy: standard, jito_bundle, or auto")
    p_check.add_argument("--jupiter-quote", default=None, help="Path to a Jupiter v6 /quote JSON file")
    p_check.add_argument("--input-usd-price", default="1.00", help="USD price of Jupiter inputMint token (default 1.00)")
    p_check.add_argument("--input-decimals", type=int, default=None, help="Override Jupiter inputMint decimals")
    _add_shared_flags(p_check)

    p_demo = sub.add_parser("demo", help="Run canonical BLOCKED vs PASSED comparison and optionally export dashboard")
    p_demo.add_argument("--full", action="store_true", help="Include v0.2 Jito over-tip and Auto-Jito MEV saver showcase cards")
    _add_shared_flags(p_demo)

    p_session = sub.add_parser("session", help="Run multi-trade session with drawdown and loss-streak circuit breaker")
    p_session.add_argument("--bankroll", default="50.00", help="Starting USDC bankroll")
    p_session.add_argument("--max-drawdown", default="2.50", help="Maximum session drawdown limit in USD")
    p_session.add_argument("--max-drawdown-pct", default="10.0", help="Maximum session drawdown limit in percent")
    p_session.add_argument("--max-consec-losses", type=int, default=2, help="Maximum consecutive realized losses before halt")
    p_session.add_argument("--stress-losses", action="store_true", help="Simulate 2 adverse realized fills to demonstrate breaker halt")
    _add_shared_flags(p_session)

    args = parser.parse_args(argv)
    snapshot = _resolve_snapshot(args)

    if args.command == "check":
        if args.jupiter_quote:
            quote, route_summary = load_jupiter_v6_quote_file(
                args.jupiter_quote,
                label=args.label,
                gross_edge_bps=Decimal(str(args.gross_edge_bps)),
                input_decimals=args.input_decimals,
                input_usd_price=Decimal(str(args.input_usd_price)),
                tx_count=args.tx_count,
                new_ata_count=args.new_atas if "--new-atas" in (argv or sys.argv) else 0,
                ata_reclaimable=args.ata_reclaimable,
                jito_tip_lamports=args.jito_tip_lamports,
                route_mode=args.route_mode,
                min_net_ev_usd=Decimal(str(args.min_net_ev)),
            )
            results = [evaluate_trade(quote, snapshot)]
            extra_summary = {
                "jupiter_route": {
                    "hop_count": route_summary.hop_count,
                    "amm_labels": list(route_summary.amm_labels),
                    "slippage_bps": str(route_summary.slippage_bps),
                    "price_impact_bps": str(route_summary.price_impact_bps),
                    "estimated_cu": route_summary.estimated_cu,
                }
            }
        else:
            if args.notional is None:
                parser.error("--notional is required unless --jupiter-quote is provided")
            quote = TradeQuoteInput(
                label=args.label or "Custom Solana Micro-Trade",
                notional_usd=Decimal(str(args.notional)),
                gross_edge_bps=Decimal(str(args.gross_edge_bps)),
                surface_slippage_bps=Decimal(str(args.surface_slip_bps)),
                multihop_drag_bps=Decimal(str(args.multihop_drag_bps)),
                risk_buffer_bps=Decimal(str(args.risk_buffer_bps)),
                compute_units_per_tx=args.cu_limit,
                tx_count=args.tx_count,
                new_ata_count=args.new_atas,
                ata_reclaimable=args.ata_reclaimable,
                min_net_ev_usd=Decimal(str(args.min_net_ev)),
                jito_tip_lamports=args.jito_tip_lamports,
                mev_exposure_bps=Decimal(str(args.mev_exposure_bps)),
                route_mode=args.route_mode,
            )
            results = [evaluate_trade(quote, snapshot)]
            extra_summary = None

        if args.export_html:
            out = write_dashboard_html(results, Path(args.export_html))
            if not args.json:
                print(f"[exported] HTML dashboard -> {out}", file=sys.stderr)

        if args.json:
            payload = [r.to_dict() for r in results]
            if extra_summary is not None:
                payload[0]["jupiter_route"] = extra_summary["jupiter_route"]
            print(json.dumps(payload, indent=2))
        else:
            for idx, res in enumerate(results):
                if idx:
                    print()
                _print_result(res)
        return 0

    if args.command == "demo":
        quotes = build_full_demo_quotes() if args.full else build_demo_quotes()
        results = [evaluate_trade(q, snapshot) for q in quotes]
        session_sum = None
        if args.full:
            guard = SessionDrawdownGuard(
                SessionConfig(
                    starting_bankroll_usd=Decimal("50.00"),
                    max_drawdown_usd=Decimal("2.50"),
                    max_consecutive_losses=2,
                )
            )
            for q in quotes:
                guard.evaluate_and_step(q, snapshot)
            session_sum = guard.summary()

        if args.export_html:
            out = write_dashboard_html(results, Path(args.export_html), session_summary=session_sum)
            if not args.json:
                print(f"[exported] HTML dashboard -> {out}", file=sys.stderr)

        if args.json:
            print(json.dumps([r.to_dict() for r in results], indent=2))
        else:
            for idx, res in enumerate(results):
                if idx:
                    print()
                _print_result(res)
        return 0

    # args.command == "session"
    quotes = build_full_demo_quotes()
    guard = SessionDrawdownGuard(
        SessionConfig(
            starting_bankroll_usd=Decimal(str(args.bankroll)),
            max_drawdown_usd=Decimal(str(args.max_drawdown)),
            max_drawdown_pct=Decimal(str(args.max_drawdown_pct)),
            max_consecutive_losses=args.max_consec_losses,
        )
    )
    results = [evaluate_trade(q, snapshot) for q in quotes]
    if args.stress_losses:
        stress_quotes = (
            TradeQuoteInput("Stress-1: $50 SOL/USDC Adverse Fill", Decimal("50"), Decimal("110"), Decimal("15"), Decimal("15"), new_ata_count=0),
            TradeQuoteInput("Stress-2: $45 Auto-Jito Adverse Fill", Decimal("45"), Decimal("95"), Decimal("12"), Decimal("14"), new_ata_count=0, jito_tip_lamports=150_000, mev_exposure_bps=Decimal("35"), route_mode="auto"),
            TradeQuoteInput("Stress-3: $40 Clean Rebalance (Halted)", Decimal("40"), Decimal("115"), Decimal("10"), Decimal("14"), new_ata_count=0),
        )
        overrides = (Decimal("-1.40"), Decimal("-1.35"), None)
        for sq, ov in zip(stress_quotes, overrides):
            guard.evaluate_and_step(sq, snapshot, realized_pnl_override=ov)
        results = [evaluate_trade(sq, snapshot) for sq in stress_quotes]
    else:
        for q in quotes:
            guard.evaluate_and_step(q, snapshot)

    sess_summary = guard.summary()
    if args.export_html:
        out = write_dashboard_html(results, Path(args.export_html), session_summary=sess_summary)
        if not args.json:
            print(f"[exported] HTML dashboard -> {out}", file=sys.stderr)

    if args.json:
        print(
            json.dumps(
                {
                    "summary": sess_summary,
                    "records": [r.to_dict() for r in guard.records],
                },
                indent=2,
            )
        )
    else:
        print("SolGuard EV v0.2 — Session Drawdown Circuit Breaker")
        print("-" * 80)
        for rec in guard.records:
            print(
                f"#{rec.index} {rec.label:<42} | {rec.gate_decision:<7} | "
                f"pnl={fmt_usd(rec.realized_pnl_usd)} | eq=${rec.equity_after_usd:.2f} | "
                f"dd=${rec.drawdown_usd:.2f} | {', '.join(rec.reason_codes)}"
            )
        print("-" * 80)
        print(
            f"Ending=${sess_summary['ending_equity_usd']} | Halted={sess_summary['halted']} "
            f"({sess_summary['halt_reason'] or 'NONE'})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

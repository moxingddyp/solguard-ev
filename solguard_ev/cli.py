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
    NetworkFeeSnapshot,
    SolGuardResult,
    TradeQuoteInput,
    evaluate_trade,
    fmt_usd,
)
from .report import write_dashboard_html
from .rpc import DEFAULT_DEFI_ACCOUNTS, MAINNET_RPC_URL, fetch_mainnet_snapshot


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


def _print_result(res: SolGuardResult) -> None:
    print(f"=== {res.label} ===")
    print(f"  Snapshot       : {res.snapshot.source} | slot={res.snapshot.slot} | SOL=${res.snapshot.sol_price_usd}")
    print(f"  ATA Rent (165B): {res.snapshot.ata_rent_lamports:,} lamports | Priority={res.snapshot.priority_fee_microlamports_per_cu:,} uL/CU")
    print(f"  Naive v0.1     : {fmt_usd(res.naive_quote_usd)}  (gross {fmt_usd(res.gross_edge_usd)} - surface slip ${res.surface_slippage_usd:.4f})")
    print(f"  Hidden Costs   : -${res.total_hidden_cost_usd:.4f}  (base=${res.base_fee_usd:.4f}, prio=${res.priority_fee_usd:.4f}, ata=${res.ata_rent_usd:.4f}, hop=${res.multihop_drag_usd:.4f}, buf=${res.risk_buffer_usd:.4f})")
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
    p_check.add_argument("--label", default="Custom Solana Micro-Trade")
    p_check.add_argument("--notional", required=True, help="Notional size in USDC (e.g. 20)")
    p_check.add_argument("--gross-edge-bps", required=True, help="Gross spread edge in bps (e.g. 80 for 0.80%%)")
    p_check.add_argument("--surface-slip-bps", default="10", help="Surface AMM slippage in bps")
    p_check.add_argument("--multihop-drag-bps", default="18", help="Extra multi-hop / round-trip drag in bps")
    p_check.add_argument("--risk-buffer-bps", default="0", help="Optional execution buffer in bps")
    p_check.add_argument("--cu-limit", type=int, default=200_000, help="Compute units per transaction")
    p_check.add_argument("--tx-count", type=int, default=2, help="Number of transactions in round-trip")
    p_check.add_argument("--new-atas", type=int, default=1, help="New SPL Associated Token Accounts created")
    p_check.add_argument("--ata-reclaimable", action="store_true", help="Waive ATA rent if account is closed in-flow")
    p_check.add_argument("--min-net-ev", default="0.01", help="Minimum Net-EV floor in USD")
    _add_shared_flags(p_check)

    p_demo = sub.add_parser("demo", help="Run canonical BLOCKED vs PASSED comparison and optionally export dashboard")
    _add_shared_flags(p_demo)

    args = parser.parse_args(argv)
    snapshot = _resolve_snapshot(args)

    if args.command == "check":
        quote = TradeQuoteInput(
            label=args.label,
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
        )
        results = [evaluate_trade(quote, snapshot)]
    else:
        blocked_q, passed_q = build_demo_quotes()
        results = [evaluate_trade(blocked_q, snapshot), evaluate_trade(passed_q, snapshot)]

    if args.export_html:
        out = write_dashboard_html(results, Path(args.export_html))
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


if __name__ == "__main__":
    raise SystemExit(main())

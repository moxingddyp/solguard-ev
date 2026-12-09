"""Unit tests for SolGuard EV core math, fee gates, live-RPC parsing, and CLI."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from solguard_ev.cli import build_demo_quotes
from solguard_ev.core import (
    DEFAULT_BENCHMARK_SNAPSHOT,
    NetworkFeeSnapshot,
    TradeQuoteInput,
    evaluate_trade,
    fmt_usd,
    naive_float_quote_usd,
)
from solguard_ev.report import write_dashboard_html
from solguard_ev.rpc import fetch_mainnet_snapshot


class SolGuardEVTests(unittest.TestCase):
    def test_blocked_new_ata_micro_trade_matches_expected_flip(self) -> None:
        blocked_q, _ = build_demo_quotes()
        naive = naive_float_quote_usd(20.0, 80.0, 10.0)
        res = evaluate_trade(blocked_q, DEFAULT_BENCHMARK_SNAPSHOT)

        self.assertAlmostEqual(naive, 0.14, places=6)
        self.assertEqual(fmt_usd(res.naive_quote_usd), "+$0.14")
        self.assertEqual(fmt_usd(res.true_net_ev_usd), "-$0.21")
        self.assertEqual(res.decision, "BLOCKED")
        self.assertIn("ATA_RENT_AND_PRIORITY_FEE_EXCEED_EDGE", res.reason_codes)
        self.assertIn("NEGATIVE_NET_EV", res.reason_codes)

    def test_passed_reused_ata_positive_ev_trade(self) -> None:
        _, passed_q = build_demo_quotes()
        res = evaluate_trade(passed_q, DEFAULT_BENCHMARK_SNAPSHOT)

        self.assertEqual(res.ata_rent_usd, Decimal("0"))
        self.assertEqual(fmt_usd(res.true_net_ev_usd), "+$0.38")
        self.assertEqual(res.decision, "PASSED")
        self.assertEqual(res.reason_codes, ("NET_EV_POSITIVE_CLEARS_FLOOR",))

    def test_priority_fee_spike_blocks_reused_ata_trade(self) -> None:
        congested = NetworkFeeSnapshot(
            source="congested-slot-test",
            slot=400_000_000,
            sol_price_usd=Decimal("150.00"),
            ata_rent_lamports=2_039_280,
            priority_fee_microlamports_per_cu=5_000_000,  # 5M uL/CU congestion spike
        )
        quote = TradeQuoteInput(
            label="Congested Slot Swap",
            notional_usd=Decimal("30.00"),
            gross_edge_bps=Decimal("60"),
            surface_slippage_bps=Decimal("10"),
            multihop_drag_bps=Decimal("5"),
            compute_units_per_tx=200_000,
            tx_count=2,
            new_ata_count=0,
        )
        res = evaluate_trade(quote, congested)
        self.assertEqual(res.decision, "BLOCKED")
        self.assertIn("PRIORITY_FEE_EXCEEDS_EDGE", res.reason_codes)
        self.assertLess(res.true_net_ev_usd, Decimal("0"))

    def test_multihop_drag_blocks_thin_spread(self) -> None:
        quiet = NetworkFeeSnapshot(
            source="quiet-slot",
            slot=400_000_001,
            sol_price_usd=Decimal("150.00"),
            ata_rent_lamports=1_488_440,
            priority_fee_microlamports_per_cu=1_000,
        )
        quote = TradeQuoteInput(
            label="Thin Multi-Hop Spread",
            notional_usd=Decimal("25.00"),
            gross_edge_bps=Decimal("22"),
            surface_slippage_bps=Decimal("10"),
            multihop_drag_bps=Decimal("15"),
            new_ata_count=0,
        )
        res = evaluate_trade(quote, quiet)
        self.assertEqual(res.decision, "BLOCKED")
        self.assertIn("MULTIHOP_DRAG_EXCEEDS_EDGE", res.reason_codes)

    def test_ata_reclaimable_flag_waives_rent_lock(self) -> None:
        quote = TradeQuoteInput(
            label="CloseAccount Reclaimed Flow",
            notional_usd=Decimal("20.00"),
            gross_edge_bps=Decimal("80"),
            surface_slippage_bps=Decimal("10"),
            multihop_drag_bps=Decimal("18"),
            new_ata_count=1,
            ata_reclaimable=True,
        )
        res = evaluate_trade(quote, DEFAULT_BENCHMARK_SNAPSHOT)
        self.assertEqual(res.ata_rent_usd, Decimal("0"))
        self.assertEqual(res.decision, "PASSED")
        self.assertGreater(res.true_net_ev_usd, Decimal("0.09"))

    def test_min_net_ev_floor_blocks_dust_profit(self) -> None:
        quote = TradeQuoteInput(
            label="Dust Profit Below Floor",
            notional_usd=Decimal("20.00"),
            gross_edge_bps=Decimal("30"),
            surface_slippage_bps=Decimal("10"),
            multihop_drag_bps=Decimal("15"),
            new_ata_count=0,
            min_net_ev_usd=Decimal("0.05"),
        )
        res = evaluate_trade(quote, DEFAULT_BENCHMARK_SNAPSHOT)
        self.assertEqual(res.decision, "BLOCKED")
        self.assertEqual(res.reason_codes, ("BELOW_MIN_NET_EV_FLOOR",))
        self.assertGreater(res.true_net_ev_usd, Decimal("0"))

    def test_decimal_precision_avoids_binary_float_drift(self) -> None:
        quote = TradeQuoteInput(
            label="Exact Decimal Check",
            notional_usd=Decimal("10.00"),
            gross_edge_bps=Decimal("30"),
            surface_slippage_bps=Decimal("10"),
            multihop_drag_bps=Decimal("0"),
            new_ata_count=0,
            tx_count=1,
            compute_units_per_tx=0,
        )
        zero_base = NetworkFeeSnapshot(
            source="zero-fee",
            slot=1,
            sol_price_usd=Decimal("100.00"),
            ata_rent_lamports=0,
            priority_fee_microlamports_per_cu=0,
            base_sig_lamports=0,
        )
        res = evaluate_trade(quote, zero_base)
        self.assertEqual(res.gross_edge_usd, Decimal("0.030"))
        self.assertEqual(res.surface_slippage_usd, Decimal("0.010"))
        self.assertEqual(res.true_net_ev_usd, Decimal("0.020"))

    def test_rpc_client_parses_account_scoped_fees_and_live_rent(self) -> None:
        calls: list[tuple[str, list[object]]] = []

        def fake_rpc(_endpoint: str, method: str, params: list[object], _timeout: float) -> object:
            calls.append((method, params))
            if method == "getSlot":
                return 479_131_807
            if method == "getMinimumBalanceForRentExemption":
                return 1_488_440
            if method == "getRecentPrioritizationFees":
                return [{"slot": i, "prioritizationFee": fee} for i, fee in enumerate([0, 0, 5_000, 25_000, 96_430, 753_295])]
            raise AssertionError(f"unexpected method {method}")

        snap = fetch_mainnet_snapshot(percentile=0.90, rpc_caller=fake_rpc)
        self.assertTrue(snap.live_rpc)
        self.assertEqual(snap.slot, 479_131_807)
        self.assertEqual(snap.ata_rent_lamports, 1_488_440)
        self.assertEqual(snap.priority_fee_microlamports_per_cu, 96_430)
        self.assertEqual(calls[1], ("getMinimumBalanceForRentExemption", [165]))
        self.assertEqual(len(calls[2][1]), 1)  # scoped account array passed

    def test_rpc_client_falls_back_cleanly_on_network_error(self) -> None:
        def failing_rpc(_endpoint: str, _method: str, _params: list[object], _timeout: float) -> object:
            raise TimeoutError("RPC timeout")

        snap = fetch_mainnet_snapshot(rpc_caller=failing_rpc)
        self.assertFalse(snap.live_rpc)
        self.assertIn("fallback-fixture(TimeoutError)", snap.source)
        self.assertEqual(snap.ata_rent_lamports, DEFAULT_BENCHMARK_SNAPSHOT.ata_rent_lamports)

    def test_invalid_inputs_rejected_at_boundary(self) -> None:
        with self.assertRaises(ValueError):
            TradeQuoteInput("Bad", Decimal("-10"), Decimal("50"), Decimal("10"))
        with self.assertRaises(ValueError):
            TradeQuoteInput("Bad", Decimal("10"), Decimal("50"), Decimal("-1"))

    def test_cli_json_and_html_export_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            html_out = Path(tmpdir) / "panel.html"
            proc = subprocess.run(
                [sys.executable, "-m", "solguard_ev", "demo", "--json", "--export-html", str(html_out)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(len(payload), 2)
            self.assertEqual(payload[0]["decision"], "BLOCKED")
            self.assertEqual(payload[1]["decision"], "PASSED")
            content = html_out.read_text(encoding="utf-8")
            self.assertIn("ATA_RENT_AND_PRIORITY_FEE_EXCEED_EDGE", content)
            self.assertIn("+$0.38", content)
            self.assertIn("-$0.21", content)

    def test_dashboard_writer_requires_non_empty_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with self.assertRaises(ValueError):
                write_dashboard_html([], Path(tmpdir) / "empty.html")


if __name__ == "__main__":
    unittest.main(verbosity=2)

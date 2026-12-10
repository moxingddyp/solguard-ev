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

from solguard_ev.cli import build_demo_quotes, build_full_demo_quotes
from solguard_ev.core import (
    DEFAULT_BENCHMARK_SNAPSHOT,
    NetworkFeeSnapshot,
    TradeQuoteInput,
    evaluate_trade,
    fmt_usd,
    naive_float_quote_usd,
)
from solguard_ev.jupiter import load_jupiter_v6_quote_file, parse_jupiter_v6_quote
from solguard_ev.report import write_dashboard_html
from solguard_ev.rpc import fetch_mainnet_snapshot
from solguard_ev.session import SessionConfig, SessionDrawdownGuard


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

    def test_jito_overtip_blocks_micro_trade(self) -> None:
        quote = TradeQuoteInput(
            label="Jito Over-Tip",
            notional_usd=Decimal("20.00"),
            gross_edge_bps=Decimal("80"),
            surface_slippage_bps=Decimal("10"),
            multihop_drag_bps=Decimal("14"),
            new_ata_count=0,
            jito_tip_lamports=1_500_000,
            mev_exposure_bps=Decimal("20"),
            route_mode="jito_bundle",
        )
        res = evaluate_trade(quote, DEFAULT_BENCHMARK_SNAPSHOT)
        self.assertEqual(res.decision, "BLOCKED")
        self.assertEqual(res.selected_route, "jito_bundle")
        self.assertIn("JITO_TIP_EXCEEDS_EDGE", res.reason_codes)
        self.assertIn("NEGATIVE_NET_EV", res.reason_codes)
        self.assertEqual(res.jito_tip_usd, Decimal("0.22500"))
        self.assertLess(res.true_net_ev_usd, Decimal("0"))

    def test_public_mev_sandwich_risk_blocks_standard_route(self) -> None:
        quote = TradeQuoteInput(
            label="Public MEV Sandwich",
            notional_usd=Decimal("30.00"),
            gross_edge_bps=Decimal("65"),
            surface_slippage_bps=Decimal("15"),
            multihop_drag_bps=Decimal("16"),
            compute_units_per_tx=180_000,
            new_ata_count=0,
            mev_exposure_bps=Decimal("42"),
            route_mode="standard",
        )
        res = evaluate_trade(quote, DEFAULT_BENCHMARK_SNAPSHOT)
        self.assertEqual(res.decision, "BLOCKED")
        self.assertEqual(res.selected_route, "standard")
        self.assertIn("MEV_SANDWICH_RISK_EXCEEDS_EDGE", res.reason_codes)
        self.assertGreater(res.mev_risk_usd, Decimal("0.12"))

    def test_auto_route_selects_jito_when_mev_exceeds_tip_and_computes_breakeven(self) -> None:
        _, _, _, jito_auto = build_full_demo_quotes()
        res = evaluate_trade(jito_auto, DEFAULT_BENCHMARK_SNAPSHOT)
        self.assertEqual(res.decision, "PASSED")
        self.assertEqual(res.selected_route, "jito_bundle")
        self.assertEqual(res.mev_risk_usd, Decimal("0"))
        self.assertEqual(res.jito_tip_usd, Decimal("0.0225"))
        self.assertEqual(res.mev_savings_usd, Decimal("0.1350"))
        self.assertIsNotNone(res.jito_breakeven_notional_usd)
        self.assertEqual(
            res.jito_breakeven_notional_usd.quantize(Decimal("0.01")),
            Decimal("6.43"),
        )
        self.assertIn("JITO_ROUTE_SELECTED_SAVES_MEV", res.reason_codes)
        self.assertEqual(fmt_usd(res.true_net_ev_usd), "+$0.27")

    def test_auto_route_keeps_standard_below_jito_breakeven_notional(self) -> None:
        quote = TradeQuoteInput(
            label="Tiny Notional Below Jito Breakeven",
            notional_usd=Decimal("10.00"),
            gross_edge_bps=Decimal("180"),
            surface_slippage_bps=Decimal("10"),
            multihop_drag_bps=Decimal("10"),
            new_ata_count=0,
            jito_tip_lamports=500_000,  # $0.075 tip
            mev_exposure_bps=Decimal("25"),  # $0.025 MEV risk -> standard cheaper
            route_mode="auto",
        )
        res = evaluate_trade(quote, DEFAULT_BENCHMARK_SNAPSHOT)
        self.assertEqual(res.selected_route, "standard")
        self.assertEqual(res.jito_tip_usd, Decimal("0"))
        self.assertEqual(res.mev_risk_usd, Decimal("0.0250"))
        self.assertEqual(res.decision, "PASSED")

    def test_invalid_jito_or_route_mode_rejected(self) -> None:
        with self.assertRaises(ValueError):
            TradeQuoteInput("Bad Tip", Decimal("20"), Decimal("80"), Decimal("10"), jito_tip_lamports=-1)
        with self.assertRaises(ValueError):
            TradeQuoteInput("Bad MEV", Decimal("20"), Decimal("80"), Decimal("10"), mev_exposure_bps=Decimal("-5"))
        with self.assertRaises(ValueError):
            TradeQuoteInput("Bad Route", Decimal("20"), Decimal("80"), Decimal("10"), route_mode="private_rpc")

    def test_jupiter_v6_quote_parser_extracts_hops_cu_slippage_and_notional(self) -> None:
        sample_path = ROOT / "examples" / "jupiter_v6_quote_sample.json"
        quote, summary = load_jupiter_v6_quote_file(
            sample_path,
            gross_edge_bps=Decimal("60"),
            jito_tip_lamports=250_000,
            route_mode="auto",
        )
        self.assertEqual(summary.hop_count, 3)
        self.assertEqual(summary.amm_labels, ("Whirlpool", "Raydium CLMM", "Meteora DLMM"))
        self.assertEqual(summary.estimated_cu, 315_000)
        self.assertEqual(quote.notional_usd, Decimal("25"))
        self.assertEqual(quote.surface_slippage_bps, Decimal("22.00"))
        self.assertEqual(quote.multihop_drag_bps, Decimal("22"))
        self.assertEqual(quote.mev_exposure_bps, Decimal("28.00"))
        res = evaluate_trade(quote, DEFAULT_BENCHMARK_SNAPSHOT)
        self.assertEqual(res.decision, "BLOCKED")
        self.assertEqual(res.selected_route, "jito_bundle")

    def test_jupiter_v6_quote_parser_rejects_malformed_or_zero_amounts(self) -> None:
        with self.assertRaises(ValueError):
            parse_jupiter_v6_quote({"inAmount": "1000"}, gross_edge_bps=Decimal("50"))
        with self.assertRaises(ValueError):
            parse_jupiter_v6_quote(
                {"inAmount": "0", "outAmount": "100", "slippageBps": 50, "routePlan": [{"swapInfo": {"label": "Whirlpool"}}]},
                gross_edge_bps=Decimal("50"),
            )
        with self.assertRaises(ValueError):
            parse_jupiter_v6_quote(
                {"inAmount": "1000000", "outAmount": "100", "slippageBps": 50, "routePlan": []},
                gross_edge_bps=Decimal("50"),
            )

    def test_session_drawdown_guard_blocks_bad_trade_without_tripping_streak(self) -> None:
        blocked_q, passed_q = build_demo_quotes()
        guard = SessionDrawdownGuard(
            SessionConfig(
                starting_bankroll_usd=Decimal("50.00"),
                max_drawdown_usd=Decimal("2.50"),
                max_consecutive_losses=2,
            )
        )
        r1 = guard.evaluate_and_step(blocked_q, DEFAULT_BENCHMARK_SNAPSHOT)
        self.assertEqual(r1.gate_decision, "BLOCKED")
        self.assertFalse(r1.executed)
        self.assertEqual(guard.consecutive_losses, 0)
        self.assertEqual(guard.equity_usd, Decimal("50.00"))

        r2 = guard.evaluate_and_step(passed_q, DEFAULT_BENCHMARK_SNAPSHOT)
        self.assertEqual(r2.gate_decision, "PASSED")
        self.assertTrue(r2.executed)
        self.assertFalse(guard.halted)
        self.assertGreater(guard.equity_usd, Decimal("50.30"))

    def test_session_drawdown_guard_halts_on_max_drawdown_usd(self) -> None:
        _, passed_q = build_demo_quotes()
        guard = SessionDrawdownGuard(
            SessionConfig(
                starting_bankroll_usd=Decimal("50.00"),
                max_drawdown_usd=Decimal("2.50"),
                max_consecutive_losses=5,
            )
        )
        r1 = guard.evaluate_and_step(passed_q, DEFAULT_BENCHMARK_SNAPSHOT, realized_pnl_override=Decimal("-1.40"))
        self.assertTrue(r1.executed)
        self.assertFalse(guard.halted)
        r2 = guard.evaluate_and_step(passed_q, DEFAULT_BENCHMARK_SNAPSHOT, realized_pnl_override=Decimal("-1.35"))
        self.assertTrue(r2.executed)
        self.assertTrue(guard.halted)
        self.assertEqual(guard.halt_reason, "SESSION_MAX_DRAWDOWN_USD_BREACHED")
        r3 = guard.evaluate_and_step(passed_q, DEFAULT_BENCHMARK_SNAPSHOT)
        self.assertEqual(r3.gate_decision, "HALTED")
        self.assertFalse(r3.executed)
        self.assertTrue(r3.halted_before_trade)
        self.assertIn("CIRCUIT_BREAKER_HALTED", r3.reason_codes)

    def test_session_drawdown_guard_halts_on_consecutive_loss_streak(self) -> None:
        _, passed_q = build_demo_quotes()
        guard = SessionDrawdownGuard(
            SessionConfig(
                starting_bankroll_usd=Decimal("50.00"),
                max_drawdown_usd=Decimal("10.00"),
                max_drawdown_pct=Decimal("20.0"),
                max_consecutive_losses=2,
            )
        )
        guard.evaluate_and_step(passed_q, DEFAULT_BENCHMARK_SNAPSHOT, realized_pnl_override=Decimal("-0.20"))
        self.assertFalse(guard.halted)
        guard.evaluate_and_step(passed_q, DEFAULT_BENCHMARK_SNAPSHOT, realized_pnl_override=Decimal("-0.25"))
        self.assertTrue(guard.halted)
        self.assertEqual(guard.halt_reason, "MAX_CONSECUTIVE_LOSSES_BREACHED")

    def test_cli_jupiter_quote_demo_full_and_session_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            html_out = Path(tmpdir) / "full_panel.html"
            demo_proc = subprocess.run(
                [sys.executable, "-m", "solguard_ev", "demo", "--full", "--json", "--export-html", str(html_out)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=True,
            )
            demo_payload = json.loads(demo_proc.stdout)
            self.assertEqual(len(demo_payload), 4)
            self.assertEqual(demo_payload[2]["decision"], "BLOCKED")
            self.assertEqual(demo_payload[3]["decision"], "PASSED")
            self.assertEqual(demo_payload[3]["selected_route"], "jito_bundle")
            html_text = html_out.read_text(encoding="utf-8")
            self.assertIn("SolGuard EV v0.2", html_text)
            self.assertIn("JITO BUNDLE", html_text)

            jup_proc = subprocess.run(
                [
                    sys.executable, "-m", "solguard_ev", "check",
                    "--jupiter-quote", str(ROOT / "examples" / "jupiter_v6_quote_sample.json"),
                    "--gross-edge-bps", "60",
                    "--jito-tip-lamports", "250000",
                    "--route-mode", "auto",
                    "--json",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=True,
            )
            jup_payload = json.loads(jup_proc.stdout)
            self.assertEqual(jup_payload[0]["jupiter_route"]["hop_count"], 3)
            self.assertEqual(jup_payload[0]["decision"], "BLOCKED")

            sess_proc = subprocess.run(
                [sys.executable, "-m", "solguard_ev", "session", "--stress-losses", "--json"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=True,
            )
            sess_payload = json.loads(sess_proc.stdout)
            self.assertTrue(sess_payload["summary"]["halted"])
            self.assertEqual(sess_payload["summary"]["halt_reason"], "SESSION_MAX_DRAWDOWN_USD_BREACHED")

    def test_twelve_trade_replay_experiment_lifts_pnl(self) -> None:
        exp_dir = str(ROOT / "experiments")
        if exp_dir not in sys.path:
            sys.path.insert(0, exp_dir)
        from experiments.naive_vs_guarded import run_experiment

        out = run_experiment()
        self.assertEqual(out["total_trades"], 12)
        self.assertEqual(out["blocked_traps"], 8)
        self.assertEqual(out["guarded_executed"], 4)
        self.assertEqual(fmt_usd(out["naive_realized"]), "+$0.39")
        self.assertEqual(fmt_usd(out["guarded_realized"]), "+$1.24")
        self.assertTrue(out["session_stress_summary"]["halted"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

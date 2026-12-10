"""Multi-trade session drawdown circuit breaker for micro-capital Solana bots."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from .core import (
    DEFAULT_BENCHMARK_SNAPSHOT,
    NetworkFeeSnapshot,
    TradeQuoteInput,
    USD_CENT,
    USD_MICRO,
    evaluate_trade,
)

PCT_SCALE = Decimal("100")


@dataclass(frozen=True)
class SessionConfig:
    """Risk bounds enforced across a trading session."""

    starting_bankroll_usd: Decimal
    max_drawdown_usd: Decimal
    max_drawdown_pct: Decimal = Decimal("10.0")
    max_consecutive_losses: int = 3

    def __post_init__(self) -> None:
        if self.starting_bankroll_usd <= 0:
            raise ValueError("starting_bankroll_usd must be positive")
        if self.max_drawdown_usd <= 0:
            raise ValueError("max_drawdown_usd must be positive")
        if self.max_drawdown_pct <= 0:
            raise ValueError("max_drawdown_pct must be positive")
        if self.max_consecutive_losses < 1:
            raise ValueError("max_consecutive_losses must be >= 1")


@dataclass(frozen=True)
class SessionStepRecord:
    """Audit record for one trade attempted against the session guard."""

    index: int
    label: str
    gate_decision: str  # "PASSED", "BLOCKED", or "HALTED"
    executed: bool
    halted_before_trade: bool
    expected_net_ev_usd: Decimal
    realized_pnl_usd: Decimal
    equity_after_usd: Decimal
    drawdown_usd: Decimal
    consecutive_losses: int
    reason_codes: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        raw = asdict(self)
        for key in ("expected_net_ev_usd", "realized_pnl_usd", "equity_after_usd", "drawdown_usd"):
            raw[key] = str(Decimal(raw[key]).quantize(USD_MICRO, rounding=ROUND_HALF_UP))
        raw["reason_codes"] = list(self.reason_codes)
        return raw


class SessionDrawdownGuard:
    """Stateful pre-sign session guard that halts execution on drawdown or loss streaks."""

    def __init__(self, config: SessionConfig) -> None:
        self.config = config
        self.equity_usd: Decimal = Decimal(config.starting_bankroll_usd)
        self.peak_equity_usd: Decimal = Decimal(config.starting_bankroll_usd)
        self.max_observed_drawdown_usd: Decimal = Decimal("0")
        self.consecutive_losses: int = 0
        self.halted: bool = False
        self.halt_reason: str | None = None
        self.records: list[SessionStepRecord] = []

    @property
    def current_drawdown_usd(self) -> Decimal:
        return max(Decimal("0"), self.peak_equity_usd - self.equity_usd)

    @property
    def current_drawdown_pct(self) -> Decimal:
        return (self.current_drawdown_usd / self.config.starting_bankroll_usd) * PCT_SCALE

    def evaluate_and_step(
        self,
        quote: TradeQuoteInput,
        snapshot: NetworkFeeSnapshot = DEFAULT_BENCHMARK_SNAPSHOT,
        *,
        realized_pnl_override: Decimal | None = None,
    ) -> SessionStepRecord:
        """Evaluate a trade and enforce session-level drawdown / consecutive-loss halts."""
        idx = len(self.records) + 1
        if self.halted:
            rec = SessionStepRecord(
                index=idx,
                label=quote.label,
                gate_decision="HALTED",
                executed=False,
                halted_before_trade=True,
                expected_net_ev_usd=Decimal("0"),
                realized_pnl_usd=Decimal("0"),
                equity_after_usd=self.equity_usd,
                drawdown_usd=self.current_drawdown_usd,
                consecutive_losses=self.consecutive_losses,
                reason_codes=("CIRCUIT_BREAKER_HALTED", self.halt_reason or "CIRCUIT_BREAKER_HALTED"),
            )
            self.records.append(rec)
            return rec

        res = evaluate_trade(quote, snapshot)
        if res.decision != "PASSED":
            rec = SessionStepRecord(
                index=idx,
                label=quote.label,
                gate_decision="BLOCKED",
                executed=False,
                halted_before_trade=False,
                expected_net_ev_usd=res.true_net_ev_usd,
                realized_pnl_usd=Decimal("0"),
                equity_after_usd=self.equity_usd,
                drawdown_usd=self.current_drawdown_usd,
                consecutive_losses=self.consecutive_losses,
                reason_codes=res.reason_codes,
            )
            self.records.append(rec)
            return rec

        realized = (
            Decimal(str(realized_pnl_override))
            if realized_pnl_override is not None
            else res.true_net_ev_usd
        )
        self.equity_usd += realized
        if self.equity_usd > self.peak_equity_usd:
            self.peak_equity_usd = self.equity_usd

        dd_usd = self.current_drawdown_usd
        if dd_usd > self.max_observed_drawdown_usd:
            self.max_observed_drawdown_usd = dd_usd
        dd_pct = self.current_drawdown_pct

        if realized < 0:
            self.consecutive_losses += 1
        else:
            self.consecutive_losses = 0

        reasons = list(res.reason_codes)
        if dd_usd >= self.config.max_drawdown_usd:
            self.halted = True
            self.halt_reason = "SESSION_MAX_DRAWDOWN_USD_BREACHED"
            reasons.append(self.halt_reason)
        elif dd_pct >= self.config.max_drawdown_pct:
            self.halted = True
            self.halt_reason = "SESSION_MAX_DRAWDOWN_PCT_BREACHED"
            reasons.append(self.halt_reason)
        elif self.consecutive_losses >= self.config.max_consecutive_losses:
            self.halted = True
            self.halt_reason = "MAX_CONSECUTIVE_LOSSES_BREACHED"
            reasons.append(self.halt_reason)

        rec = SessionStepRecord(
            index=idx,
            label=quote.label,
            gate_decision="PASSED",
            executed=True,
            halted_before_trade=False,
            expected_net_ev_usd=res.true_net_ev_usd,
            realized_pnl_usd=realized,
            equity_after_usd=self.equity_usd,
            drawdown_usd=dd_usd,
            consecutive_losses=self.consecutive_losses,
            reason_codes=tuple(reasons),
        )
        self.records.append(rec)
        return rec

    def summary(self) -> dict[str, Any]:
        """Return a JSON-serializable summary of the session guard state."""
        executed = sum(1 for r in self.records if r.executed)
        blocked = sum(1 for r in self.records if r.gate_decision == "BLOCKED")
        halted_count = sum(1 for r in self.records if r.gate_decision == "HALTED")
        net_pnl = self.equity_usd - self.config.starting_bankroll_usd
        return {
            "starting_bankroll_usd": str(self.config.starting_bankroll_usd.quantize(USD_CENT, rounding=ROUND_HALF_UP)),
            "ending_equity_usd": str(self.equity_usd.quantize(USD_CENT, rounding=ROUND_HALF_UP)),
            "net_pnl_usd": str(net_pnl.quantize(USD_CENT, rounding=ROUND_HALF_UP)),
            "peak_equity_usd": str(self.peak_equity_usd.quantize(USD_CENT, rounding=ROUND_HALF_UP)),
            "current_drawdown_usd": str(self.current_drawdown_usd.quantize(USD_CENT, rounding=ROUND_HALF_UP)),
            "max_observed_drawdown_usd": str(self.max_observed_drawdown_usd.quantize(USD_CENT, rounding=ROUND_HALF_UP)),
            "max_drawdown_limit_usd": str(self.config.max_drawdown_usd.quantize(USD_CENT, rounding=ROUND_HALF_UP)),
            "max_consecutive_losses_limit": self.config.max_consecutive_losses,
            "consecutive_losses": self.consecutive_losses,
            "halted": self.halted,
            "halt_reason": self.halt_reason,
            "total_evaluated": len(self.records),
            "executed_trades": executed,
            "blocked_trades": blocked,
            "halted_trades": halted_count,
        }

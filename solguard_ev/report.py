"""Generate a self-contained dark-terminal HTML diagnostic dashboard for SolGuard EV."""

from __future__ import annotations

import html
from decimal import Decimal
from pathlib import Path
from typing import Sequence

from .core import LAMPORTS_PER_SOL, SolGuardResult, fmt_usd


def _fmt_4(value: Decimal, signed: bool = False) -> str:
    sign = "+" if signed and value > 0 else ("-" if signed and value < 0 else "")
    return f"{sign}${abs(value):.4f}"


def render_dashboard_html(results: Sequence[SolGuardResult], title: str = "SolGuard EV — Pre-Sign Diagnostic Console") -> str:
    if not results:
        raise ValueError("results must not be empty")
    snap = results[0].snapshot
    ata_sol = Decimal(snap.ata_rent_lamports) / LAMPORTS_PER_SOL

    cards_html: list[str] = []
    for res in results:
        is_pass = res.decision == "PASSED"
        badge_cls = "badge-pass" if is_pass else "badge-block"
        border_cls = "card-pass" if is_pass else "card-block"
        ev_cls = "num-pass" if is_pass else "num-block"
        reasons = ", ".join(res.reason_codes)
        net_bps = f"{res.net_ev_bps:+.1f} bps"
        cards_html.append(
            f"""
            <article class="card {border_cls}">
              <div class="card-head">
                <div>
                  <div class="eyebrow">TRADE PRE-SIGN AUDIT</div>
                  <h2>{html.escape(res.label)}</h2>
                </div>
                <span class="badge {badge_cls}">{html.escape(res.decision)}</span>
              </div>

              <div class="compare-grid">
                <div class="metric-box">
                  <div class="metric-label">v0.1 Naive Float Quote</div>
                  <div class="metric-val num-naive">{fmt_usd(res.naive_quote_usd)}</div>
                  <div class="metric-sub">Gross {fmt_usd(res.gross_edge_usd)} &minus; Surface Slip {_fmt_4(res.surface_slippage_usd)}</div>
                </div>
                <div class="metric-box metric-box-focus">
                  <div class="metric-label">SolGuard True Net-EV</div>
                  <div class="metric-val {ev_cls}">{fmt_usd(res.true_net_ev_usd)}</div>
                  <div class="metric-sub">Notional {fmt_usd(res.notional_usd, signed=False)} &middot; Net {net_bps}</div>
                </div>
              </div>

              <table class="ledger">
                <tbody>
                  <tr><td>Gross Edge</td><td class="mono pos">{_fmt_4(res.gross_edge_usd, signed=True)}</td></tr>
                  <tr><td>Surface AMM Slippage</td><td class="mono neg">&minus;{_fmt_4(res.surface_slippage_usd)}</td></tr>
                  <tr><td>Solana Base Signatures</td><td class="mono neg">&minus;{_fmt_4(res.base_fee_usd)}</td></tr>
                  <tr><td>Dynamic CU Priority Fee</td><td class="mono neg">&minus;{_fmt_4(res.priority_fee_usd)}</td></tr>
                  <tr><td>SPL ATA Rent Lock (165B)</td><td class="mono {'muted' if res.ata_rent_usd == 0 else 'neg'}">{'$0.0000 (reused ATA)' if res.ata_rent_usd == 0 else '&minus;' + _fmt_4(res.ata_rent_usd)}</td></tr>
                  <tr><td>Multi-Hop / Round-Trip Drag</td><td class="mono neg">&minus;{_fmt_4(res.multihop_drag_usd)}</td></tr>
                  {f'<tr><td>Execution Risk Buffer</td><td class="mono neg">&minus;{_fmt_4(res.risk_buffer_usd)}</td></tr>' if res.risk_buffer_usd > 0 else ''}
                  <tr class="total-row">
                    <td>True Post-Fee Net-EV</td>
                    <td class="mono {ev_cls}">{_fmt_4(res.true_net_ev_usd, signed=True)} ({fmt_usd(res.true_net_ev_usd)})</td>
                  </tr>
                </tbody>
              </table>

              <div class="reason-bar {badge_cls}-bar">
                <span class="mono">GATE REASON:</span> <code>{html.escape(reasons)}</code>
              </div>
            </article>
            """
        )

    blocked_n = sum(1 for r in results if r.decision == "BLOCKED")
    passed_n = sum(1 for r in results if r.decision == "PASSED")
    avoided_loss = sum((-r.true_net_ev_usd for r in results if r.decision == "BLOCKED" and r.true_net_ev_usd < 0), Decimal("0"))
    rpc_badge = "LIVE MAINNET RPC" if snap.live_rpc else "DETERMINISTIC BENCHMARK FIXTURE"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{html.escape(title)}</title>
<style>
  :root {{
    --bg: #070B12;
    --panel: #0E1522;
    --panel-2: #121C2D;
    --border: #22304A;
    --text: #E9F0FF;
    --muted: #8FA3C4;
    --sol-green: #14F195;
    --sol-purple: #9945FF;
    --cyan: #22D3EE;
    --red: #FF4D6D;
    --amber: #F5B841;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 28px 36px;
    background: radial-gradient(circle at 12% 0%, rgba(153,69,255,0.16), transparent 42%),
                radial-gradient(circle at 88% 8%, rgba(20,241,149,0.12), transparent 40%),
                var(--bg);
    color: var(--text);
    font-family: "Ubuntu Sans", "Noto Sans", "Liberation Sans", sans-serif;
  }}
  .mono, code {{
    font-family: "Ubuntu Mono", "Noto Sans Mono", "DejaVu Sans Mono", monospace;
  }}
  .topbar {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding-bottom: 18px;
    border-bottom: 1px solid var(--border);
    margin-bottom: 22px;
  }}
  .brand {{
    display: flex;
    align-items: center;
    gap: 14px;
  }}
  .logo {{
    width: 44px;
    height: 44px;
    border-radius: 10px;
    background: linear-gradient(135deg, var(--sol-purple), var(--sol-green));
    display: grid;
    place-items: center;
    font-weight: 800;
    color: #061019;
    font-size: 20px;
  }}
  h1 {{ margin: 0; font-size: 26px; letter-spacing: -0.02em; }}
  .subtitle {{ color: var(--muted); font-size: 14px; margin-top: 3px; }}
  .pill-row {{ display: flex; gap: 10px; align-items: center; }}
  .pill {{
    padding: 7px 12px;
    border-radius: 999px;
    background: var(--panel);
    border: 1px solid var(--border);
    font-size: 13px;
    color: var(--cyan);
  }}
  .telemetry {{
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 14px;
    margin-bottom: 22px;
  }}
  .stat {{
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px 16px;
  }}
  .stat-k {{ color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: 0.06em; }}
  .stat-v {{ font-size: 22px; font-weight: 700; margin-top: 6px; }}
  .cards {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(480px, 1fr));
    gap: 20px;
  }}
  .card {{
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 20px 22px;
    box-shadow: 0 18px 40px rgba(0, 0, 0, 0.35);
  }}
  .card-block {{ border-top: 4px solid var(--red); }}
  .card-pass {{ border-top: 4px solid var(--sol-green); }}
  .card-head {{
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 16px;
  }}
  .eyebrow {{ color: var(--muted); font-size: 11px; letter-spacing: 0.08em; }}
  .card h2 {{ margin: 4px 0 0; font-size: 19px; }}
  .badge {{
    padding: 6px 12px;
    border-radius: 8px;
    font-weight: 800;
    font-size: 13px;
    letter-spacing: 0.06em;
  }}
  .badge-block {{ background: rgba(255,77,109,0.16); color: var(--red); border: 1px solid rgba(255,77,109,0.45); }}
  .badge-pass {{ background: rgba(20,241,149,0.15); color: var(--sol-green); border: 1px solid rgba(20,241,149,0.45); }}
  .compare-grid {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
    margin-bottom: 16px;
  }}
  .metric-box {{
    background: var(--panel-2);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 12px 14px;
  }}
  .metric-box-focus {{ border-color: #36507A; }}
  .metric-label {{ color: var(--muted); font-size: 12px; }}
  .metric-val {{ font-size: 32px; font-weight: 800; margin: 4px 0; }}
  .metric-sub {{ color: var(--muted); font-size: 12px; }}
  .num-naive {{ color: var(--amber); }}
  .num-block {{ color: var(--red); }}
  .num-pass {{ color: var(--sol-green); }}
  .ledger {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
  .ledger td {{ padding: 7px 4px; border-bottom: 1px dashed rgba(143,163,196,0.18); }}
  .ledger td:last-child {{ text-align: right; }}
  .pos {{ color: var(--sol-green); }}
  .neg {{ color: #FF8FA3; }}
  .muted {{ color: var(--muted); }}
  .total-row td {{ border-bottom: none; padding-top: 10px; font-weight: 700; font-size: 15px; }}
  .reason-bar {{
    margin-top: 14px;
    padding: 10px 12px;
    border-radius: 10px;
    font-size: 12.5px;
    word-break: break-word;
  }}
  .badge-block-bar {{ background: rgba(255,77,109,0.11); border: 1px solid rgba(255,77,109,0.35); color: #FFD2DA; }}
  .badge-pass-bar {{ background: rgba(20,241,149,0.10); border: 1px solid rgba(20,241,149,0.35); color: #C9FDE5; }}
</style>
</head>
<body>
  <header class="topbar">
    <div class="brand">
      <div class="logo mono">SG</div>
      <div>
        <h1>SolGuard EV &mdash; Pre-Sign Net-EV Diagnostic Console</h1>
        <div class="subtitle">Zero-dependency Decimal fee gate for Solana micro-capital ($10&ndash;$50 USDC) execution</div>
      </div>
    </div>
    <div class="pill-row mono">
      <span class="pill">{html.escape(rpc_badge)}</span>
      <span class="pill">SLOT #{snap.slot:,}</span>
    </div>
  </header>

  <section class="telemetry">
    <div class="stat">
      <div class="stat-k">SPL ATA Rent (165 B)</div>
      <div class="stat-v mono">{ata_sol:.8f} SOL</div>
    </div>
    <div class="stat">
      <div class="stat-k">Scoped Priority Fee</div>
      <div class="stat-v mono">{snap.priority_fee_microlamports_per_cu:,} &micro;L/CU</div>
    </div>
    <div class="stat">
      <div class="stat-k">Gate Summary</div>
      <div class="stat-v mono"><span class="num-block">{blocked_n} BLOCKED</span> / <span class="num-pass">{passed_n} PASSED</span></div>
    </div>
    <div class="stat">
      <div class="stat-k">Hidden Loss Avoided</div>
      <div class="stat-v mono num-pass">{fmt_usd(avoided_loss, signed=False)}</div>
    </div>
  </section>

  <main class="cards">
    {''.join(cards_html)}
  </main>
</body>
</html>
"""


def write_dashboard_html(results: Sequence[SolGuardResult], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_dashboard_html(results), encoding="utf-8")
    return path

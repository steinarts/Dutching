"""
Console output for dutching findings.
"""
from __future__ import annotations

from models import Finding


def _fmt_cover(cover_selections: list[tuple[str, float]]) -> str:
    parts = [f"{name} @ {odds:.2f}" for name, odds in cover_selections]
    return "\n              ".join(parts)


def print_finding(f: Finding, index: int | None = None) -> None:
    header = f"[#{index}]" if index is not None else "[FINDING]"
    cover_str = _fmt_cover(f.cover_selections)
    print(
        f"\n{header} ─────────────────────────────────────────────"
        f"\n  Event    : {f.event_name}"
        f"\n  Start    : {f.start_time}"
        f"\n  EventId  : {f.event_id}"
        f"\n  Target   : {f.target_market_name}"
        f"\n             {f.target_selection_name} @ {f.target_odds:.2f}"
        f"\n  Cover    : {cover_str}"
        f"\n  Synthetic: {f.o_cover:.4f}"
        f"\n  Edge     : {f.edge * 100:.2f}%"
    )


def print_summary(findings: list[Finding], min_edge: float = 0.02, max_edge: float = 0.30) -> None:
    if not findings:
        print(f"\nNo dutching opportunities found (edge {min_edge * 100:.0f}%–{max_edge * 100:.0f}%).")
        return

    sorted_findings = sorted(findings, key=lambda x: x.edge, reverse=True)
    print(
        f"\n{'=' * 55}"
        f"\nDutching opportunities found: {len(sorted_findings)}"
        f"  (threshold: {min_edge * 100:.0f}% ≤ edge ≤ {max_edge * 100:.0f}%)"
        f"\n{'=' * 55}"
    )
    for i, f in enumerate(sorted_findings, 1):
        print_finding(f, index=i)

    print(f"\n{'─' * 55}")
    print(
        f"Best edge : {sorted_findings[0].edge * 100:.2f}%"
        f"  ({sorted_findings[0].event_name} – "
        f"{sorted_findings[0].target_selection_name})"
    )

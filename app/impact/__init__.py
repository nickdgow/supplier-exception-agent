"""Deterministic build-impact logic (PRD §5b). No model calls in this package, ever.

All shortfall, date and units-at-risk numbers the product shows come from here.
"""

from app.impact.netting import (
    BuildImpact,
    Delivery,
    Demand,
    ImpactResult,
    OpenLine,
    PartPosition,
    assess_impact,
)

__all__ = [
    "BuildImpact",
    "Delivery",
    "Demand",
    "ImpactResult",
    "OpenLine",
    "PartPosition",
    "assess_impact",
]

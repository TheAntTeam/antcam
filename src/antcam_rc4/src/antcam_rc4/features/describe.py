"""Human-readable one-line summaries of machining features (UI lists, logs, reports)."""

from __future__ import annotations

from antcam_rc4.features.models import FeatureKind, MachiningFeature

__all__ = ["KIND_LABELS", "feature_summary"]

KIND_LABELS: dict[FeatureKind, str] = {
    FeatureKind.HOLE: "Holes",
    FeatureKind.POCKET: "Pockets",
    FeatureKind.SLOT: "Slots",
    FeatureKind.BOSS: "Bosses",
    FeatureKind.CHAMFER: "Chamfers",
    FeatureKind.FILLET: "Fillets",
    FeatureKind.CONTOUR: "Contours",
    FeatureKind.FACE_PLANAR: "Planar faces",
    FeatureKind.FREEFORM: "Freeform",
}


def feature_summary(feature: MachiningFeature) -> str:
    """Return e.g. ``"Ø6.00 · depth 40.00 · through · 4th axis"`` (millimetres)."""
    parts: list[str] = []
    if feature.kind is FeatureKind.SLOT and feature.slot_width_mm is not None:
        parts.append(f"w {feature.slot_width_mm:.2f}")
        if feature.slot_length_mm is not None:
            parts.append(f"l {feature.slot_length_mm:.2f}")
    elif feature.opening_radius_mm is not None:
        parts.append(f"Ø{2.0 * feature.opening_radius_mm:.2f}")
    elif feature.area_mm2 is not None:
        parts.append(f"{feature.area_mm2:.1f} mm²")
    if feature.depth_mm is not None:
        parts.append(f"depth {feature.depth_mm:.2f}")
    if feature.through is True:
        parts.append("through")
    elif feature.through is False and feature.kind is FeatureKind.HOLE:
        parts.append("blind")
    if feature.open is True:
        parts.append(f"open ({feature.open_sides})" if feature.open_sides else "open")
    if feature.setup != "3axis":
        parts.append("4th axis" if "4axis" in feature.setup else feature.setup)
    if feature.role and feature.role not in {feature.kind.value, ""}:
        parts.insert(0, feature.role.replace("_", " "))
    return " · ".join(parts) if parts else feature.kind.value

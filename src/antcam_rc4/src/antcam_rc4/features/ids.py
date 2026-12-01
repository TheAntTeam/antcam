"""Stable feature identifiers."""

from __future__ import annotations

import hashlib

from antcam_rc4.features.models import FeatureKind


def make_feature_id(
    kind: FeatureKind,
    body_id: str,
    face_indices: tuple[int, ...],
    discriminator: str = "",
) -> str:
    payload = "|".join(
        (
            kind.value,
            body_id,
            ",".join(str(index) for index in sorted(face_indices)),
            discriminator,
        )
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]
    return f"feat_{digest}"

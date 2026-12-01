"""Deterministic feature recognition from B-rep topology."""

from antcam_rc4.features.bosses import recognize_bosses
from antcam_rc4.features.chamfers import recognize_chamfers_fillets
from antcam_rc4.features.contours import recognize_contours, reconstruct_face_loops
from antcam_rc4.features.graph import FaceGraph, FaceNode
from antcam_rc4.features.holes import recognize_holes
from antcam_rc4.features.models import (
    ContourSegment,
    ContourSegmentKind,
    FaceLoop,
    FeatureGraph,
    FeatureKind,
    FeatureOptions,
    FeatureProvenance,
    FeatureRelation,
    MachiningFeature,
)
from antcam_rc4.features.pockets import recognize_pockets
from antcam_rc4.features.recognizer import FeatureRecognizer, recognize_features

__all__ = [
    "ContourSegment",
    "ContourSegmentKind",
    "FaceGraph",
    "FaceLoop",
    "FaceNode",
    "FeatureGraph",
    "FeatureKind",
    "FeatureOptions",
    "FeatureProvenance",
    "FeatureRecognizer",
    "FeatureRelation",
    "MachiningFeature",
    "reconstruct_face_loops",
    "recognize_bosses",
    "recognize_chamfers_fillets",
    "recognize_contours",
    "recognize_features",
    "recognize_holes",
    "recognize_pockets",
]

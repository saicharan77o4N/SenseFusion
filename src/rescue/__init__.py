"""Rescue event model and fusion adapter."""

from src.fusion.missing import InformationKind

from .adapters import events_from_fusion
from .models import EventEvidence, EventKind, MissionIdentity, RescueEvent, SpatialMethod, SpatialObservation, SpatialReference
from .prioritization import PriorityConfig, prioritize_incidents
from .route_integration import ExtentMethod, HazardExtent, RescueRouteEvaluator
from .tracking import RescueTracker, TrackState, TrackingConfig

__all__ = [
    "EventEvidence", "EventKind", "InformationKind", "MissionIdentity", "RescueEvent", "SpatialMethod",
    "SpatialObservation", "SpatialReference", "RescueTracker", "TrackState", "TrackingConfig", "events_from_fusion",
    "PriorityConfig", "prioritize_incidents", "ExtentMethod", "HazardExtent", "RescueRouteEvaluator",
]

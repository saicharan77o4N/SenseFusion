"""Optional explainable multimodal evidence fusion."""
from .models import Evidence, EvidencePolarity, EvidenceContribution, FusedAssessment, FusionReport, FusedObservation
from .engine import FusionEngine, FusionPipeline

__all__ = ['Evidence', 'EvidencePolarity', 'EvidenceContribution', 'FusedAssessment', 'FusionReport', 'FusedObservation', 'FusionEngine', 'FusionPipeline']

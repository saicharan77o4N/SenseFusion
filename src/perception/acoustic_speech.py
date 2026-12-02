"""Optional composition of acoustic evidence and periodic speech transcription."""
from dataclasses import dataclass
from .acoustic_perception import AcousticPerception
from .speech_detector import SpeechDetector,SpeechEvidence


@dataclass(frozen=True)
class AcousticSpeechObservation:
    acoustic: object
    speech: SpeechEvidence


class AcousticSpeechPerception:
    """Keep sound classification and optional speech failure independent."""
    def __init__(self, *, acoustic=None, speech=None):
        self.acoustic=acoustic if acoustic is not None else AcousticPerception()
        self.speech_error=None
        try:self.speech=speech if speech is not None else SpeechDetector()
        except Exception as exc:self.speech=None;self.speech_error=f'{type(exc).__name__}: {exc}'

    def process(self,timestamp_seconds,yamnet_selection=None,ast_selection=None,speech_selection=None):
        acoustic=self.acoustic.process(timestamp_seconds,yamnet_selection,ast_selection)
        if self.speech is None:speech=SpeechEvidence('error',error=self.speech_error)
        else:
            try:
                hint=any(match.category=='speech' for match in acoustic.matches)
                speech=self.speech.process(timestamp_seconds,speech_selection,speech_hint=hint)
            except Exception as exc:speech=SpeechEvidence('error',error=f'{type(exc).__name__}: {exc}')
        return AcousticSpeechObservation(acoustic,speech)

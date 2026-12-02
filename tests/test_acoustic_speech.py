import unittest
from types import SimpleNamespace
from src.perception.acoustic_speech import AcousticSpeechPerception
from src.perception.speech_detector import SpeechEvidence


class Acoustic:
    def __init__(self):self.matches=[]
    def process(self,*args):return SimpleNamespace(matches=self.matches)


class Speech:
    def process(self,*args,**kwargs):return SpeechEvidence('success' if kwargs['speech_hint'] else 'skipped')


class IntegrationTests(unittest.TestCase):
    def test_optional_hint_and_independent_failure(self):
        a=Acoustic();d=AcousticSpeechPerception(acoustic=a,speech=Speech())
        self.assertEqual(d.process(1).speech.status,'skipped')
        a.matches=[SimpleNamespace(category='speech')]
        self.assertEqual(d.process(2).speech.status,'success')
        d.speech=None;d.speech_error='unavailable'
        r=d.process(3);self.assertEqual(r.speech.status,'error');self.assertEqual(len(r.acoustic.matches),1)


if __name__=='__main__':unittest.main()

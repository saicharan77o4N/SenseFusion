import types
from dataclasses import replace
import unittest
import numpy as np

from src.acquisition.audio_sensor import AudioSelection,AudioWindow
from src.perception.speech_detector import SpeechDetector,match_distress


class FakeWhisper:
    def __init__(self):self.text='Help me, I am trapped.';self.calls=0;self.no_speech=.05
    def transcribe(self,a,**kwargs):
        self.calls+=1
        self.options=kwargs
        segment=types.SimpleNamespace(text=self.text,start=.1,end=.9,avg_logprob=-.2,no_speech_prob=self.no_speech,compression_ratio=1.)
        return iter([segment]),None


class SpeechTests(unittest.TestCase):
    def setUp(self):self.model=FakeWhisper();self.detector=SpeechDetector(transcriber=self.model)
    def selection(self,now=2,state='new',ident='one'):
        a=np.zeros(32000,np.float32); w=AudioWindow('audio',ident,now-2,now,16000,a,{'data_source':'simulated'},0)
        return AudioSelection(w,0,state,state=='new')
    def test_match_specific_negation_and_no_generic_help(self):
        c=self.detector.config
        self.assertTrue(match_distress('Help me!',c['distress_phrases'],c['negative_phrases']))
        self.assertFalse(match_distress('I do not need help.',c['distress_phrases'],c['negative_phrases']))
        self.assertFalse(match_distress('I can help you.',c['distress_phrases'],c['negative_phrases']))
        self.assertFalse(match_distress('This is only a drill, help me.',c['distress_phrases'],c['negative_phrases']))
    def test_periodic_hint_dedup_and_vad(self):
        r=self.detector.process(2,self.selection())
        self.assertTrue(r.possible_distress);self.assertTrue(self.model.options['vad_filter'])
        self.assertEqual(self.detector.process(2,self.selection()).status,'repeated')
        self.assertEqual(self.detector.process(3,self.selection(3,ident='two')).status,'skipped')
        self.assertEqual(self.detector.process(5,self.selection(5,ident='three'),speech_hint=True).status,'success')
        self.assertEqual(self.detector.process(10,self.selection(10,ident='four')).status,'success')
    def test_unavailable_stale_and_low_confidence(self):
        self.assertEqual(self.detector.process(0,None).status,'unavailable')
        self.assertEqual(self.detector.process(2,self.selection(state='stale')).status,'stale')
        self.model.no_speech=.99
        r=self.detector.process(2,self.selection())
        self.assertFalse(r.possible_distress);self.assertFalse(r.segments[0].accepted)

    def test_revision_of_same_window_returns_repeated_without_old_cue(self):
        selected=self.selection()
        self.assertTrue(self.detector.process(2,selected).possible_distress)
        revised=replace(selected,window=replace(selected.window,content_revision='failure',samples=np.ones(32000,np.float32)))
        result=self.detector.process(2,revised)
        self.assertEqual(result.status,'repeated')
        self.assertFalse(result.possible_distress)
        self.assertEqual(self.model.calls,1)
        self.assertEqual(self.detector.process(2,selected).status,'repeated')
        self.assertEqual(self.detector.process(5,self.selection(5,ident='next'),speech_hint=True).status,'success')
    def test_negation_split_across_segments(self):
        def split(a,**kwargs):
            def segment(text,start,end):return types.SimpleNamespace(text=text,start=start,end=end,avg_logprob=-.2,no_speech_prob=.05,compression_ratio=1.)
            return iter([segment('I do not need',.1,.8),segment('help me',.8,1.5)]),None
        self.model.transcribe=split
        self.assertFalse(self.detector.process(2,self.selection()).possible_distress)


if __name__=='__main__':unittest.main()

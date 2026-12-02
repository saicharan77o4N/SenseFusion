import json
from pathlib import Path
import unittest

import numpy as np

from src.acquisition.audio_sensor import AudioSelection,AudioWindow
from src.perception.acoustic_perception import AcousticPerception
from src.perception.audio_detector import AudioEvidence


class FakeDetector:
    def __init__(self,name):
        cfg=json.loads(Path('config/acoustic_perception.json').read_text(encoding='utf-8'))
        self.labels=tuple(dict.fromkeys(label for rule in cfg['rules'].values() for label in rule.get(name,{})))
        self.scores={};self.calls=0;self.raise_error=False
    def process(self,selection):
        self.calls+=1
        if self.raise_error:raise RuntimeError('model failed')
        w=selection.window
        return AudioEvidence('success',sensor_id=w.sensor_id,window_id=w.window_id,
            source_end_seconds=w.end_timestamp,model_input_start_seconds=w.start_timestamp,
            mission_end_seconds=w.mission_end_timestamp,
            model_sha256='model-hash',provenance=dict(w.provenance),
            raw_scores=tuple(self.scores.get(label,0.) for label in self.labels))


def selection(now,duration=1,offset=0,state='new'):
    w=AudioWindow('audio',f'{duration}:{now}',now-duration,now,16000,np.zeros(round(duration*16000),np.float32),{'data_source':'simulated'},offset)
    return AudioSelection(w,0,state,state=='new')


class AcousticTests(unittest.TestCase):
    def setUp(self):
        self.y=FakeDetector('yamnet');self.a=FakeDetector('ast')
        self.detector=AcousticPerception(yamnet=self.y,ast=self.a)

    def test_independent_routing_and_coalescing(self):
        self.y.scores={'Fire':.4};self.a.scores={'Cough':.7}
        first=self.detector.process(5,selection(5),selection(5,5))
        self.assertEqual({e.category for e in first.events},{'fire_crackle','cough'})
        self.assertTrue(all(e.is_new for e in first.events))
        again=self.detector.process(5.5,selection(5.5),selection(5.5,5))
        self.assertEqual(again.ast.status,'skipped')
        self.assertEqual(again.events[0].event_id,next(e.event_id for e in first.events if e.category=='fire_crackle'))
        self.assertFalse(again.events[0].is_new)
        later=self.detector.process(8,selection(8),None)
        self.assertTrue(later.events[0].is_new)

    def test_independent_failure_and_missing(self):
        self.y.raise_error=True;self.a.scores={'Screaming':.3}
        result=self.detector.process(5,selection(5),selection(5,5))
        self.assertEqual(result.yamnet.status,'error')
        self.assertEqual(result.ast.status,'success')
        self.assertEqual(result.events[0].category,'scream')
        empty=self.detector.process(6,None,None)
        self.assertEqual((empty.yamnet.status,empty.ast.status),('unavailable','unavailable'))

    def test_overlapping_model_windows_do_not_create_separate_events(self):
        self.y.scores={'Screaming':.4};self.a.scores={}
        first=self.detector.process(5,selection(5),None).events[0]
        self.y.scores={};self.a.scores={'Screaming':.5}
        second=self.detector.process(8,selection(8),selection(8,5)).events[0]
        self.assertEqual(second.event_id,first.event_id)
        self.assertFalse(second.is_new)

    def test_stale_context_and_future(self):
        result=self.detector.process(5,selection(5,state='stale'),selection(5,1))
        self.assertEqual(result.yamnet.status,'stale')
        self.assertEqual(result.ast.status,'insufficient_context')
        future=self.detector.process(6,selection(7),None)
        self.assertEqual(future.yamnet.status,'invalid')
        with self.assertRaises(ValueError):self.detector.process(1)


if __name__=='__main__':unittest.main()

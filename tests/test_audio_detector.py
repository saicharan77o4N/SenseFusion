import unittest
from dataclasses import replace
import numpy as np

from src.acquisition.audio_sensor import AudioWindow, AudioSelection
from src.perception.audio_detector import AudioDetector


class FakeInterpreter:
    def __init__(self, **kwargs):
        self.calls = 0
        self.samples = None
        self.scores = np.zeros((1, 521), np.float32)
        self.scores[0, 0] = .8
        self.scores[0, 1] = .4
    def allocate_tensors(self): pass
    def get_input_details(self): return [{'shape':np.array([15600]), 'dtype':np.float32, 'index':0}]
    def get_output_details(self): return [{'shape':np.array([1, 521]), 'dtype':np.float32, 'index':1}]
    def set_tensor(self, index, samples): self.samples = samples.copy()
    def invoke(self): self.calls += 1
    def get_tensor(self, index): return self.scores


class AudioDetectorTests(unittest.TestCase):
    def setUp(self):
        import json
        from pathlib import Path
        cfg = json.loads(Path('config/audio_perception.json').read_text(encoding='utf-8'))
        labels = list(cfg['thresholds'])
        labels += [f'dummy{i}' for i in range(521-len(labels))]
        self.detector = AudioDetector(interpreter_factory=FakeInterpreter, labels=labels)

    def select(self, ident='a', start=0, samples=None, state='new', age=0):
        if samples is None: samples=np.zeros(16000, np.float32)
        window=AudioWindow('audio',ident,start,start+len(samples)/16000,16000,samples,{'data_source':'simulated'},0)
        return AudioSelection(window, age, state, state == 'new')

    def test_multiple_outputs_causal_slice_and_repeated(self):
        samples=np.arange(16000,dtype=np.float32)/16000
        result=self.detector.process(self.select(samples=samples))
        self.assertEqual(result.status,'success')
        self.assertEqual(len(result.predictions),2)
        self.assertEqual(len(result.raw_scores),521)
        self.assertAlmostEqual(result.model_input_start_seconds,.025)
        np.testing.assert_array_equal(self.detector.interpreter.samples,samples[-15600:])
        self.assertEqual(self.detector.process(self.select(samples=samples,state='previous')).status,'repeated')
        self.assertEqual(self.detector.interpreter.calls,1)

    def test_stale_unavailable_invalid_and_failure(self):
        self.assertEqual(self.detector.process(None).status,'unavailable')
        self.assertEqual(self.detector.process(self.select(state='stale',age=3)).status,'stale')
        self.assertEqual(self.detector.process(self.select(samples=np.zeros(100,np.float32))).status,'invalid')
        samples=np.zeros(16000,np.float32); samples[2]=np.nan
        self.assertEqual(self.detector.process(self.select(samples=samples)).status,'invalid')
        self.detector.interpreter.scores[0,4]=np.nan
        self.assertEqual(self.detector.process(self.select()).status,'error')

    def test_out_of_order_and_changed_window_id(self):
        self.assertEqual(self.detector.process(self.select(start=1)).status,'success')
        self.assertEqual(self.detector.process(self.select(ident='a',start=2)).status,'invalid')
        self.assertEqual(self.detector.process(self.select(ident='b',start=0)).status,'invalid')

    def test_revised_same_window_does_not_reinfer_or_return_old_scores(self):
        first=self.select()
        self.assertEqual(self.detector.process(first).status,'success')
        revised=replace(first,window=replace(first.window,content_revision='failure',samples=np.ones(16000,np.float32)))
        result=self.detector.process(revised)
        self.assertEqual(result.status,'repeated')
        self.assertEqual(result.raw_scores,())
        self.assertEqual(self.detector.interpreter.calls,1)
        self.assertEqual(self.detector.process(first).status,'repeated')  # restoration, same ID
        fresh=self.select(ident='b',start=1)
        self.assertEqual(self.detector.process(fresh).status,'success')


if __name__ == '__main__': unittest.main()

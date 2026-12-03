import json
from dataclasses import replace
import unittest
from unittest.mock import patch
from pathlib import Path

import numpy as np

from src.acquisition.audio_sensor import AudioSelection,AudioWindow
from src.perception.ast_audio_detector import ASTAudioDetector


class Runner:
    def __init__(self):
        cfg=json.loads(Path('config/ast_audio_perception.json').read_text(encoding='utf-8'))
        self.labels=list(cfg['thresholds'])+[f'other{i}' for i in range(527-len(cfg['thresholds']))]
        self.calls=0
        self.samples=None
    def __call__(self,samples):
        self.calls+=1;self.samples=samples.copy()
        scores=np.zeros(527,np.float32);scores[0]=.7;scores[1]=.4
        return scores


class ASTTests(unittest.TestCase):
    def setUp(self):
        self.runner=Runner();self.detector=ASTAudioDetector(runner=self.runner)
    def selection(self,state='new',samples=None):
        if samples is None: samples=np.zeros(16000,np.float32)
        w=AudioWindow('audio','window',0,len(samples)/16000,16000,samples,{'source':'synthetic'},0)
        return AudioSelection(w,0,state,state=='new')
    def test_success_repeated_and_causal(self):
        result=self.detector.process(self.selection())
        self.assertEqual(result.status,'success')
        self.assertEqual(len(result.raw_scores),527)
        self.assertEqual(len(result.predictions),2)
        self.assertEqual(result.model_input_start_seconds,0)
        self.assertEqual(self.detector.process(self.selection('previous')).status,'repeated')
        self.assertEqual(self.runner.calls,1)
    def test_missing_stale_invalid_and_failure(self):
        self.assertEqual(self.detector.process(None).status,'unavailable')
        self.assertEqual(self.detector.process(self.selection('stale')).status,'stale')
        self.assertEqual(self.detector.process(self.selection(samples=np.zeros(10,np.float32))).status,'invalid')
        with patch.object(Runner,'__call__',return_value=np.full(527,np.nan)):
            self.assertEqual(self.detector.process(self.selection()).status,'error')

    def test_revised_same_window_is_repeated_without_old_scores(self):
        selected=self.selection()
        self.assertEqual(self.detector.process(selected).status,'success')
        revised=replace(selected,window=replace(selected.window,content_revision='failure',samples=np.ones(16000,np.float32)))
        result=self.detector.process(revised)
        self.assertEqual(result.status,'repeated')
        self.assertEqual(result.raw_scores,())
        self.assertEqual(self.runner.calls,1)
        self.assertEqual(self.detector.process(selected).status,'repeated')
        fresh=replace(selected,window=replace(selected.window,window_id='next',start_timestamp=1.,end_timestamp=2.))
        self.assertEqual(self.detector.process(fresh).status,'success')


if __name__=='__main__': unittest.main()

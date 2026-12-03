import json
from dataclasses import replace
from pathlib import Path
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from src.perception.perception_pipeline import PerceptionPipeline
from src.acquisition.audio_sensor import AudioSelection, AudioWindow
from src.acquisition.failure_injection import FailureInjector, FailureInterval, FailureMode
from tests.test_failure_injection import mission as synthetic_mission


class Detector:
    def __init__(self, fail=False): self.calls=0; self.fail=fail
    def infer(self, frame):
        self.calls += 1
        if self.fail: raise RuntimeError('test failure')
        return SimpleNamespace(status='unavailable' if frame is None else 'success', error=None)
    process = infer


class Mission:
    def __init__(self, frames): self.frames=iter(frames); self.closed=False
    def read(self): return next(self.frames, None)
    def close(self): self.closed=True


def observation(stamp, rgb=None, thermal=None):
    video=SimpleNamespace(timestamp_seconds=stamp,frames={'rgb':rgb,'thermal':thermal})
    env=SimpleNamespace(video=video)
    return SimpleNamespace(environment=env,audio=None,audio_age_seconds=None,audio_state='unavailable',audio_is_new=False)


class PerceptionPipelineTests(unittest.TestCase):
    def config(self, speech=False):
        f=tempfile.NamedTemporaryFile(mode='w',suffix='.json',delete=False)
        json.dump({'schema_version':1,'enabled':{'person':True,'fire':True,'thermal':True,'environment':True,'acoustic':False,'speech':speech},
                   'rates_hz':{'person':5,'fire':2,'thermal':5,'yamnet':2,'ast':1},'speech_context_seconds':5,'speech_max_result_age_seconds':2},f)
        f.close();self.addCleanup(Path(f.name).unlink,missing_ok=True);return f.name

    def test_failure_isolation_missing_and_cleanup(self):
        rgb=SimpleNamespace(timestamp_seconds=1.01)
        mission=Mission([observation(1,rgb)])
        detectors={'person':Detector(True),'fire':Detector(),'thermal':Detector(),'environment':Detector()}
        with PerceptionPipeline(mission,self.config(),detectors=detectors) as p:
            item=p.read()
            self.assertEqual(item.timestamp_seconds,1.01)
            self.assertEqual(item.components['person'].status,'error')
            self.assertEqual(item.components['fire'].status,'success')
            self.assertEqual(item.components['thermal'].status,'unavailable')
            self.assertIsNone(item.components['environment'].source_timestamp_seconds)
            self.assertEqual(item.health.timestamp_seconds, 1.01)
            self.assertEqual(item.reliability.timestamp_seconds, 1.01)
            self.assertTrue(any(observation.sensor_id == 'person' for observation in item.health.observations))
            self.assertIsNone(p.read())
        self.assertTrue(mission.closed)

    def test_detector_rates_configured(self):
        ds={k:Detector() for k in ('person','fire','thermal','environment')}
        mission=Mission([])
        with PerceptionPipeline(mission,self.config(),detectors=ds):
            self.assertEqual(ds['fire'].interval,.5)
            self.assertEqual(ds['person'].interval,.2)

    def test_health_failure_keeps_perception_and_unknown_reliability(self):
        class BrokenHealth:
            def assess_mission(self, *args, **kwargs): raise RuntimeError('health failed')
        ds = {k: Detector() for k in ('person', 'fire', 'thermal', 'environment')}
        with PerceptionPipeline(Mission([observation(1)]), self.config(), detectors=ds, health_monitor=BrokenHealth()) as pipeline:
            item = pipeline.read()
            self.assertIsNone(item.health)
            self.assertEqual(item.reliability.observations, ())
            self.assertIn('health_report_unavailable', item.reliability.reasons)
            self.assertEqual(item.components['person'].status, 'unavailable')

    def test_microphone_failure_shared_and_inflight_speech_superseded(self):
        started, release = threading.Event(), threading.Event()
        class Speech:
            def process(self, *args, **kwargs):
                started.set(); release.wait(timeout=3)
                return SimpleNamespace(status='success', error=None)
        class Reader:
            def read_at(self, now):
                w = synthetic_mission(now).audio
                return AudioSelection(w, 0., 'new', True)
            def close(self): pass
        class Acoustic:
            def __init__(self): self.config = {}; self.calls = []
            def process(self, now, yam, ast):
                self.calls.append((yam, ast))
                def evidence(selection):
                    return SimpleNamespace(status='success' if selection and selection.window else 'unavailable', mission_end_seconds=None, error=None)
                return SimpleNamespace(yamnet=evidence(yam), ast=evidence(ast), matches=())
        cfg = json.loads(Path(self.config(True)).read_text()); cfg['enabled']['acoustic'] = True
        f = tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False)
        json.dump(cfg, f); f.close(); self.addCleanup(Path(f.name).unlink, missing_ok=True)
        ds = {k: Detector() for k in ('person', 'fire', 'thermal', 'environment')}
        acoustic = Acoustic(); ds.update(acoustic=acoustic, speech=Speech())
        injector = FailureInjector([FailureInterval('audio', FailureMode.UNAVAILABLE, 2, 3)])
        pipeline = PerceptionPipeline(Mission([synthetic_mission(1), synthetic_mission(2), synthetic_mission(3)]),
            f.name, detectors=ds, ast_audio=Reader(), speech_audio=Reader(), failure_injector=injector)
        try:
            self.assertEqual(pipeline.read().components['speech'].status, 'pending')
            self.assertTrue(started.wait(1))
            item = pipeline.read()
            self.assertIsNone(item.mission.audio)
            self.assertIsNone(acoustic.calls[-1][0].window)
            self.assertIsNone(acoustic.calls[-1][1].window)
            self.assertEqual(item.components['speech'].status, 'superseded')
            release.set()
            pipeline._future.result(timeout=1)
            item = pipeline.read()
            self.assertEqual(item.components['speech'].status, 'superseded')
            self.assertIsNone(item.components['speech'].evidence)
        finally:
            release.set(); pipeline.close()

    def test_manual_failure_supersedes_final_speech_result(self):
        release = threading.Event()
        class Speech:
            def process(self, *args, **kwargs):
                release.wait(timeout=2)
                return SimpleNamespace(status='success', error=None)
        class Reader:
            def read_at(self, now): return AudioSelection(synthetic_mission(now).audio, 0., 'new', True)
            def close(self): pass
        ds = {k: Detector() for k in ('person', 'fire', 'thermal', 'environment')}
        ds['speech'] = Speech()
        injector = FailureInjector()
        pipeline = PerceptionPipeline(Mission([synthetic_mission(1)]), self.config(True), detectors=ds,
                                      speech_audio=Reader(), failure_injector=injector)
        self.assertEqual(pipeline.read().components['speech'].status, 'pending')
        injector.disable('audio', 1)
        release.set(); pipeline.close()
        self.assertEqual(pipeline.final_speech_result.status, 'superseded')
        self.assertIsNone(pipeline.final_speech_result.evidence)
        self.assertEqual(pipeline.final_speech_result.measurement_id, '1')
        self.assertEqual(pipeline.final_speech_result.content_revision, '')

    def test_final_speech_retains_input_identity_and_revision(self):
        class Speech:
            def process(self, *args, **kwargs): return SimpleNamespace(status='success', error=None)
        class Reader:
            def read_at(self, now):
                w = replace(synthetic_mission(now).audio, content_revision='rev-1')
                return AudioSelection(w, 0., 'new', True)
            def close(self): pass
        ds={k:Detector() for k in ('person','fire','thermal','environment')}; ds['speech']=Speech()
        pipeline=PerceptionPipeline(Mission([synthetic_mission(1)]),self.config(True),detectors=ds,speech_audio=Reader())
        self.assertEqual(pipeline.read().components['speech'].status,'pending')
        pipeline.close()
        self.assertEqual(pipeline.final_speech_result.measurement_id,'1')
        self.assertEqual(pipeline.final_speech_result.content_revision,'rev-1')

    def test_same_timestamp_manual_pulse_supersedes_speech_and_both_acoustic_inputs(self):
        started, release = threading.Event(), threading.Event()
        class Speech:
            def process(self, *args, **kwargs):
                started.set(); release.wait(timeout=2)
                return SimpleNamespace(status='success', error=None)
        class Reader:
            def read_at(self, now): return AudioSelection(synthetic_mission(now).audio, 0., 'new', True)
            def close(self): pass
        class Acoustic:
            def __init__(self): self.config = {}; self.calls = []
            def process(self, now, yam, ast):
                self.calls.append((yam, ast))
                def result(selection):
                    return SimpleNamespace(status='success' if selection and selection.window else 'unavailable', mission_end_seconds=None, error=None)
                return SimpleNamespace(yamnet=result(yam), ast=result(ast), matches=())
        cfg = json.loads(Path(self.config(True)).read_text()); cfg['enabled']['acoustic'] = True
        f = tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False)
        json.dump(cfg, f); f.close(); self.addCleanup(Path(f.name).unlink, missing_ok=True)
        detectors = {k: Detector() for k in ('person', 'fire', 'thermal', 'environment')}
        acoustic = Acoustic(); detectors.update(acoustic=acoustic, speech=Speech())
        injector = FailureInjector()
        pipeline = PerceptionPipeline(Mission([synthetic_mission(1), synthetic_mission(1)]), f.name,
            detectors=detectors, ast_audio=Reader(), speech_audio=Reader(), failure_injector=injector)
        try:
            self.assertEqual(pipeline.read().components['speech'].status, 'pending')
            self.assertTrue(started.wait(1))
            injector.disable('audio', 1); injector.enable('audio', 1)
            item = pipeline.read()
            self.assertEqual(item.components['speech'].status, 'superseded')
            self.assertIsNone(item.components['speech'].evidence)
            self.assertIsNone(acoustic.calls[-1][0].window)
            self.assertIsNone(acoustic.calls[-1][1].window)
        finally:
            release.set(); pipeline.close()

    def test_audio_transforms_reach_all_microphone_consumers(self):
        class Reader:
            def read_at(self, now): return AudioSelection(synthetic_mission(now).audio, 0., 'new', True)
            def close(self): pass
        class Speech:
            def __init__(self): self.samples = None
            def process(self, now, selection, **kwargs):
                self.samples = selection.window.samples.copy()
                return SimpleNamespace(status='success', error=None)
        class Acoustic:
            def __init__(self): self.config = {}; self.inputs = None
            def process(self, now, yam, ast):
                self.inputs = (yam.window.samples.copy(), ast.window.samples.copy())
                def evidence(): return SimpleNamespace(status='success', mission_end_seconds=None, error=None)
                return SimpleNamespace(yamnet=evidence(), ast=evidence(), matches=())
        cfg = json.loads(Path(self.config(True)).read_text()); cfg['enabled']['acoustic'] = True
        f = tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False)
        json.dump(cfg, f); f.close(); self.addCleanup(Path(f.name).unlink, missing_ok=True)
        for mode in (FailureMode.CLIPPING, FailureMode.NOISE):
            with self.subTest(mode=mode):
                acoustic, speech = Acoustic(), Speech()
                detectors = {k: Detector() for k in ('person', 'fire', 'thermal', 'environment')}
                detectors.update(acoustic=acoustic, speech=speech)
                source = synthetic_mission(1)
                injector = FailureInjector([FailureInterval('audio', mode, 0, 2)])
                with PerceptionPipeline(Mission([source]), f.name, detectors=detectors, ast_audio=Reader(), speech_audio=Reader(), failure_injector=injector) as pipeline:
                    item = pipeline.read()
                    pipeline._future.result(timeout=2)
                    np.testing.assert_array_equal(item.mission.audio.samples, acoustic.inputs[0])
                    np.testing.assert_array_equal(acoustic.inputs[0], acoustic.inputs[1])
                    np.testing.assert_array_equal(acoustic.inputs[0], speech.samples)
                    self.assertFalse(np.array_equal(source.audio.samples, item.mission.audio.samples))

    def test_speech_worker_cleanup(self):
        class Speech:
            def process(self,*args,**kwargs):
                time.sleep(.01)
                return SimpleNamespace(status='success',error=None)
        class Reader:
            def __init__(self): self.closed=False
            def read_at(self,now):
                w=SimpleNamespace(mission_end_timestamp=now)
                return SimpleNamespace(window=w,state='new',age_seconds=0)
            def close(self): self.closed=True
        reader=Reader(); mission=Mission([observation(5)])
        ds={k:Detector() for k in ('person','fire','thermal','environment')};ds['speech']=Speech()
        p=PerceptionPipeline(mission,self.config(True),detectors=ds,speech_audio=reader)
        self.assertEqual(p.read().components['speech'].status,'pending')
        p.close()
        self.assertTrue(reader.closed);self.assertTrue(mission.closed)

    def test_delayed_result_marked_stale(self):
        class Speech:
            def process(self,*args,**kwargs):
                return SimpleNamespace(status='success',error=None)
        class Reader:
            def read_at(self,now):
                return SimpleNamespace(window=SimpleNamespace(mission_end_timestamp=now),state='new',age_seconds=0)
            def close(self): pass
        ds={k:Detector() for k in ('person','fire','thermal','environment')};ds['speech']=Speech()
        with PerceptionPipeline(Mission([observation(5),observation(10)]),self.config(True),detectors=ds,speech_audio=Reader()) as p:
            self.assertEqual(p.read().components['speech'].status,'pending')
            p._future.result(timeout=1)
            result=p.read().components['speech']
            self.assertEqual(result.status,'stale')
            self.assertEqual(result.age_seconds,5)
            self.assertEqual(result.source_timestamp_seconds,5)

    def test_yamnet_rate_drops_duplicate_work(self):
        class Acoustic:
            def __init__(self): self.config={}; self.calls=[]
            def process(self,now,yam,ast):
                self.calls.append(yam)
                def evidence(status):
                    return SimpleNamespace(status=status,mission_end_seconds=None,error=None)
                return SimpleNamespace(yamnet=evidence('success' if yam else 'unavailable'),
                    ast=evidence('unavailable'),matches=())
        config=json.loads(Path(self.config()).read_text())
        config['enabled']['acoustic']=True
        f=tempfile.NamedTemporaryFile(mode='w',suffix='.json',delete=False)
        json.dump(config,f);f.close();self.addCleanup(Path(f.name).unlink,missing_ok=True)
        first=observation(1);second=observation(1.1)
        for item,stamp in ((first,1),(second,1.1)):
            item.audio=AudioWindow('audio',str(stamp),stamp-1,stamp,16000,np.zeros(16000,dtype=np.float32),{},0)
            item.audio_state='new';item.audio_is_new=True
        acoustic=Acoustic();ds={k:Detector() for k in ('person','fire','thermal','environment')};ds['acoustic']=acoustic
        with PerceptionPipeline(Mission([first,second]),f.name,detectors=ds) as p:
            self.assertEqual(p.read().components['yamnet'].status,'success')
            self.assertEqual(p.read().components['yamnet'].status,'skipped')
        self.assertIsNotNone(acoustic.calls[0]);self.assertIsNone(acoustic.calls[1])

    def test_stale_and_invalid_are_not_throttled(self):
        class Acoustic:
            def __init__(self): self.config={}
            def process(self,now,yam,ast):
                status = 'unavailable' if yam is None or yam.window is None else yam.state
                if status == 'new': status='success'
                def ev(s): return SimpleNamespace(status=s,mission_end_seconds=None,error=None)
                return SimpleNamespace(yamnet=ev(status),ast=ev('unavailable'),matches=())
        config=json.loads(Path(self.config()).read_text());config['enabled']['acoustic']=True
        f=tempfile.NamedTemporaryFile(mode='w',suffix='.json',delete=False);json.dump(config,f);f.close()
        self.addCleanup(Path(f.name).unlink,missing_ok=True)
        records=[]
        for stamp,state in ((1,'new'),(1.1,'stale'),(1.2,'invalid'),(1.3,'unavailable')):
            item=observation(stamp)
            item.audio=None if state=='unavailable' else AudioWindow('audio',str(stamp),stamp-1,stamp,16000,np.zeros(16000,dtype=np.float32),{},0)
            item.audio_state=state;item.audio_is_new=state=='new';records.append(item)
        ds={k:Detector() for k in ('person','fire','thermal','environment')};ds['acoustic']=Acoustic()
        with PerceptionPipeline(Mission(records),f.name,detectors=ds) as p:
            self.assertEqual([p.read().components['yamnet'].status for _ in records],['success','stale','invalid','unavailable'])

    def test_invalid_samples_are_never_throttled(self):
        samples=np.zeros(16000,dtype=np.float32);samples[0]=np.nan
        audio=AudioWindow('audio','bad',0,1,16000,samples,{},0)
        self.assertFalse(PerceptionPipeline._valid_yam_selection(AudioSelection(audio,0,'new',True),1))

    def test_aggregate_acoustic_states(self):
        state=lambda s: SimpleNamespace(status=s)
        for a,b,expected in [('success','success','success'),('success','error','partial'),
                             ('error','error','error'),('unavailable','unavailable','unavailable'),
                             ('stale','stale','stale'),('skipped','repeated','skipped')]:
            self.assertEqual(PerceptionPipeline._aggregate_acoustic(state(a),state(b)),expected)

    def test_final_speech_is_returned_after_end_of_stream(self):
        class Speech:
            def process(self,*args,**kwargs): return SimpleNamespace(status='success',error=None)
        class Reader:
            def read_at(self,now): return SimpleNamespace(window=SimpleNamespace(mission_end_timestamp=now),state='new',age_seconds=0)
            def close(self): pass
        ds={k:Detector() for k in ('person','fire','thermal','environment')};ds['speech']=Speech()
        p=PerceptionPipeline(Mission([observation(5)]),self.config(True),detectors=ds,speech_audio=Reader())
        p.read(); self.assertIsNone(p.read())
        self.assertEqual(p.final_speech_result.status,'success')
        self.assertEqual(p.final_speech_result.source_timestamp_seconds,5)

    def test_cleanup_attempts_all_resources(self):
        closed=[]
        class Reader:
            def __init__(self,name,fail=False): self.name=name;self.fail=fail
            def close(self):
                closed.append(self.name)
                if self.fail: raise RuntimeError('close failure')
        ds={k:Detector() for k in ('person','fire','thermal','environment')}
        mission=Mission([])
        p=PerceptionPipeline(mission,self.config(),detectors=ds,ast_audio=Reader('ast',True),speech_audio=Reader('speech'))
        with self.assertRaisesRegex(RuntimeError,'close failure'): p.close()
        self.assertEqual(closed,['ast','speech']);self.assertTrue(mission.closed)

    def test_environment_retains_reading_times_and_independent_age(self):
        env=observation(10);env.environment.gas=SimpleNamespace(timestamp_seconds=8)
        env.environment.temperature=SimpleNamespace(timestamp_seconds=9.9)
        env.environment.gas_state=env.environment.temperature_state='current'
        mission=Mission([env]);mission.environment_pipeline=SimpleNamespace(
            _gas=SimpleNamespace(max_age=1),_temperature=SimpleNamespace(max_age=1),video_pipeline=None)
        ds={k:Detector() for k in ('person','fire','thermal','environment')}
        with PerceptionPipeline(mission,self.config(),detectors=ds) as p:
            result=p.read().components
            self.assertEqual(result['environment_gas'].source_timestamp_seconds,8)
            self.assertEqual(result['environment_gas'].age_seconds,2)
            self.assertEqual(result['environment_gas'].status,'stale')
            self.assertEqual(result['environment_temperature'].source_timestamp_seconds,9.9)
            self.assertAlmostEqual(result['environment_temperature'].age_seconds,.1)
            self.assertEqual(result['environment_temperature'].status,'current')

    def test_auxiliary_reader_initialization_isolated_and_context_derived(self):
        class Acoustic:
            def __init__(self):
                self.config={'ast_min_context_seconds':3}
                self.detectors={'ast':SimpleNamespace(config={'context_seconds':7})}
            def process(self,now,yam,ast):
                def ev(s): return SimpleNamespace(status=s,mission_end_seconds=None,error=None)
                return SimpleNamespace(yamnet=ev('unavailable'),ast=ev('unavailable'),matches=())
        class Speech:
            def process(self,*args,**kwargs): return SimpleNamespace(status='no_speech',error=None)
        class Reader:
            def read_at(self,now): return SimpleNamespace(window=None)
            def close(self): pass
        calls=[]
        def create(path,sensor_id,**kwargs):
            calls.append((sensor_id,kwargs['window_duration']))
            if sensor_id=='ast': raise OSError('ast failed')
            return Reader()
        config=json.loads(Path(self.config(True)).read_text());config['enabled']['acoustic']=True
        f=tempfile.NamedTemporaryFile(mode='w',suffix='.json',delete=False);json.dump(config,f);f.close()
        self.addCleanup(Path(f.name).unlink,missing_ok=True)
        mission=Mission([observation(1)])
        mission.audio_sensor=SimpleNamespace(path='unused',timeline_offset=0,provenance={},max_age=1)
        ds={k:Detector() for k in ('person','fire','thermal','environment')};ds.update(acoustic=Acoustic(),speech=Speech())
        with patch('src.perception.perception_pipeline.AudioSensor',side_effect=create):
            with PerceptionPipeline(mission,f.name,detectors=ds) as p:
                result=p.read().components
                self.assertEqual(result['ast'].status,'error')
                self.assertEqual(result['speech'].status,'unavailable')
                self.assertEqual(result['fire'].status,'unavailable')
        self.assertEqual(calls,[('ast',7),('speech',5)])

    def test_final_speech_staleness_is_reported(self):
        release=threading.Event()
        class Speech:
            def process(self,*args,**kwargs):
                release.wait(timeout=2)
                return SimpleNamespace(status='success',error=None)
        class Reader:
            def read_at(self,now): return SimpleNamespace(window=SimpleNamespace(mission_end_timestamp=now),state='new',age_seconds=0)
            def close(self): pass
        ds={k:Detector() for k in ('person','fire','thermal','environment')};ds['speech']=Speech()
        p=PerceptionPipeline(Mission([observation(5),observation(10)]),self.config(True),detectors=ds,speech_audio=Reader())
        self.assertEqual(p.read().components['speech'].status,'pending')
        self.assertEqual(p.read().components['speech'].status,'pending')
        release.set();self.assertIsNone(p.read())
        self.assertEqual(p.final_speech_result.status,'stale')
        self.assertEqual(p.final_speech_result.age_seconds,5)

    def test_speech_reader_runtime_failure_isolated(self):
        class Speech: pass
        class Reader:
            def read_at(self,now): raise OSError('reader failed')
            def close(self): pass
        ds={k:Detector() for k in ('person','fire','thermal','environment')};ds['speech']=Speech()
        with PerceptionPipeline(Mission([observation(1)]),self.config(True),detectors=ds,speech_audio=Reader()) as p:
            result=p.read().components
            self.assertEqual(result['speech'].status,'error')
            self.assertEqual(result['fire'].status,'unavailable')

    def test_speech_reader_initialization_failure_isolated(self):
        mission=Mission([observation(1)])
        mission.audio_sensor=SimpleNamespace(path='unused',timeline_offset=0,provenance={},max_age=1)
        ds={k:Detector() for k in ('person','fire','thermal','environment')};ds['speech']=object()
        with patch('src.perception.perception_pipeline.AudioSensor',side_effect=OSError('speech open failure')):
            with PerceptionPipeline(mission,self.config(True),detectors=ds) as p:
                result=p.read().components
                self.assertEqual(result['speech'].status,'error')
                self.assertEqual(result['fire'].status,'unavailable')

    def test_ast_reader_runtime_failure_isolated(self):
        class Acoustic:
            def __init__(self): self.config={}
            def process(self,now,yam,ast):
                def ev(s): return SimpleNamespace(status=s,mission_end_seconds=None,error=None)
                return SimpleNamespace(yamnet=ev('success'),ast=ev('unavailable'),matches=())
        class Reader:
            def read_at(self,now): raise OSError('ast reader failed')
            def close(self): pass
        cfg=json.loads(Path(self.config()).read_text());cfg['enabled']['acoustic']=True
        f=tempfile.NamedTemporaryFile(mode='w',suffix='.json',delete=False);json.dump(cfg,f);f.close()
        self.addCleanup(Path(f.name).unlink,missing_ok=True)
        ds={k:Detector() for k in ('person','fire','thermal','environment')};ds['acoustic']=Acoustic()
        with PerceptionPipeline(Mission([observation(1)]),f.name,detectors=ds,ast_audio=Reader()) as p:
            results=p.read().components
            self.assertEqual(results['ast'].status,'error')
            self.assertEqual(results['yamnet'].status,'success')
            self.assertEqual(results['acoustic'].status,'partial')


if __name__ == '__main__': unittest.main()

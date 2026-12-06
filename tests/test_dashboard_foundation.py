import http.client
import json
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from dashboard.service import DashboardService, MISSIONS
from dashboard.server import DashboardHTTPServer
from src.runtime import MissionDefinition, MissionMode, MissionRuntime, PlaybackController
from tests.test_mission_runtime import FixtureSource

EPOCH = 1_583_836_591_182_590_977


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.sources=[]
        def player(key):
            def source(identity):
                s=FixtureSource(identity,times=(EPOCH,EPOCH+100_000_000));self.sources.append(s);return s
            return PlaybackController(MissionRuntime(MissionDefinition(key, MissionMode.SYNTHETIC),source),speed=None)
        self.service=DashboardService(player)
        self.addCleanup(self.service.close)

    def run_action(self,action,**params):
        return self.service.execute(dict(action=action,**params))

    def start(self,**kwargs):
        return self.run_action('start',mission='demo',**kwargs)

    def test_catalog_and_idle(self):
        self.assertLessEqual(set(MISSIONS), {m['id'] for m in self.service.catalog()})
        self.assertIsNone(self.service.status()['playback'])
        self.assertRaises(RuntimeError,self.run_action,'poll')

    def test_pause_step_resume_stop(self):
        self.start(paused=True)
        first=self.run_action('step')['playback']['runtime']
        self.assertEqual(first['last_timestamp_ns'],str(EPOCH))
        self.assertEqual(first['state'],'paused')
        self.run_action('resume')
        second=self.run_action('poll')['playback']['runtime']
        self.assertEqual(second['last_timestamp_ns'],str(EPOCH+100_000_000))
        self.run_action('pause'); self.run_action('stop')
        self.assertEqual(self.sources[0].closed,1)
        self.assertIsNone(self.service.status()['playback']['runtime']['current'])

    def test_restart_and_switch(self):
        old=self.start()['playback']['runtime']['mission']['clock_id']
        self.assertRaises(RuntimeError,self.run_action,'start',mission='fire')
        new=self.run_action('restart')['playback']['runtime']['mission']['clock_id']
        self.assertNotEqual(old,new); self.assertEqual(self.sources[0].closed,1)
        self.run_action('stop')
        self.assertEqual(self.run_action('start',mission='fire')['selected'],'fire')

    def test_assessment_current_not_cached(self):
        self.start(paused=True);self.run_action('step')
        a=self.run_action('assess',force=True)['assessment']
        self.assertEqual(a['timestamp_ns'],str(EPOCH))
        self.assertNotIn('assessment',self.service.status())
        self.assertIsNone(self.run_action('step')['assessment'])
        self.assertIsNone(self.run_action('stop')['assessment'])

    def test_explicit_failure_explains_why_staged_decision_cannot_be_assessed(self):
        self.start()
        p = self.service.player
        with patch.object(p, '_clock', return_value=p._last_clock):
            self.run_action('set_speed', speed=1)
            self.run_action('poll')
            self.run_action('poll')
            self.run_action('pause')
            result = self.service.execute({'action': 'assess', 'force': True}, compact=True)
            self.assertIsNone(result['assessment'])
            self.assertIn('staged decision', result['assessment_error'])
            self.assertEqual(result['playback']['runtime']['last_timestamp_ns'], str(EPOCH))
            self.assertEqual(self.sources[0].assessed, 0)

    def test_stale_report_rejected(self):
        self.start(paused=True);self.run_action('step')
        p=self.service.player; real=p.assess
        def bad(**kw):
            report=real(**kw); report['timestamp_ns']-=1;return report
        p.assess=bad
        self.assertRaises(ValueError,self.run_action,'assess',force=True)

    def test_compact_preserves_full_payload_and_assessment_identity(self):
        self.start()
        compact = self.service.execute({'action':'poll'}, compact=True)
        full = self.service.status()['playback']['runtime']
        self.assertEqual(full['current'], {'nested': {'value': 1}})
        self.assertEqual(compact['playback']['runtime'], {**full, 'current': {}})
        assessed = self.service.execute({'action':'assess', 'force':True}, compact=True)['assessment']
        self.assertEqual(assessed['timestamp_ns'], str(EPOCH))
        self.assertEqual(assessed['data'], {})
        self.assertEqual(self.sources[0].reads, 1)

    def test_camera_and_navigation_polling_do_not_request_batching(self):
        self.run_action('start', mission='fire')
        p = self.service.player
        with patch.object(p, 'poll', wraps=p.poll) as poll:
            self.service.execute({'action':'poll'}, compact=True, cameras=True)
            poll.assert_called_once_with(compact=True, batch=False)
        self.run_action('stop')
        self.run_action('start', mission='navigation')
        p = self.service.player
        with patch.object(p, 'poll', wraps=p.poll) as poll:
            self.service.execute({'action':'poll'}, compact=True)
            poll.assert_called_once_with(compact=True, batch=False)

    def test_invalid_commands_do_not_open_source(self):
        for cmd in ([],{'action':[]},{'action':'start','mission':'../secret'},
                    {'action':'start','mission':'demo','paused':'true'},
                    {'action':'start','mission':'demo','path':'secret'}, {'action':'shell'}):
            with self.subTest(cmd=cmd): self.assertRaises(ValueError,self.service.execute,cmd)
        self.assertFalse(self.sources)

    def test_cleanup_uncertainty_blocks_switch(self):
        self.start();self.sources[0].close_error=OSError('fixture')
        self.run_action('stop')
        self.assertRaises(RuntimeError,self.run_action,'start',mission='fire')
        self.assertEqual(len(self.sources),1)

    def test_speed_validation(self):
        self.start();self.assertRaises(ValueError,self.run_action,'set_speed',speed=3)
        self.assertEqual(self.run_action('set_speed',speed=2)['playback']['requested_speed'],2)
        self.assertRaises(ValueError,self.run_action,'set_speed')

    def test_eof_clears_current(self):
        self.start();self.run_action('poll');self.run_action('poll')
        end=self.run_action('poll')['playback']['runtime']
        self.assertEqual(end['state'],'completed');self.assertIsNone(end['current'])
        self.assertEqual(self.sources[0].closed,1)


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.server=DashboardHTTPServer(0,DashboardService())
        self.thread=threading.Thread(target=self.server.serve_forever,kwargs={'poll_interval':.01},daemon=True);self.thread.start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.thread.join,2);self.addCleanup(self.server.shutdown)

    def request(self,method,path,body=None,headers=None):
        c=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=2)
        try:
            c.request(method,path,body,headers or {});r=c.getresponse();return r.status,r.read()
        finally:c.close()

    def test_catalog_static_and_unknown(self):
        status,body=self.request('GET','/api/missions');self.assertEqual(status,200)
        self.assertLessEqual({'demo', 'fire', 'navigation', 'navigation_extended', 'ignite', 'return_validation'},
                             {m['id'] for m in json.loads(body)['missions']})
        self.assertEqual(self.request('GET','/')[0],200)
        self.assertEqual(self.request('GET','/../config/missions/fire_scene_01.json')[0],404)

    def test_query_urls_and_classic_without_a_build(self):
        with TemporaryDirectory() as directory, patch('dashboard.server.FRONTEND', Path(directory).resolve()):
            home = self.request('GET', '/?utm_source=chatgpt.com')
            self.assertEqual(home[0], 200)
            self.assertEqual(home, self.request('GET', '/classic?v=1'))
            self.assertEqual(self.request('GET', '/app.js?v=1')[0], 200)
            self.assertEqual(self.request('GET', '/api/status?probe=1')[0], 200)

    def test_built_assets_and_traversal(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root/'index.html').write_bytes(b'<main>React</main>')
            (root/'assets').mkdir()
            (root/'assets'/'index-123.js').write_bytes(b'// bundle')
            with patch('dashboard.server.FRONTEND', root):
                self.assertEqual(self.request('GET', '/?campaign=demo'), (200, b'<main>React</main>'))
                self.assertEqual(self.request('GET', '/assets/index-123.js?x=1'), (200, b'// bundle'))
                self.assertEqual(self.request('GET', '/classic')[0], 200)
                for path in ('/assets/../index.html', '/assets/%2e%2e/index.html',
                             '/assets/..%5cindex-123.js', '/assets/index-123.js.map',
                             '/frontend/package-lock.json'):
                    with self.subTest(path=path):
                        self.assertEqual(self.request('GET', path+'?x=1')[0], 404)
                self.assertEqual(self.request('GET', '/?x=1', headers={'Host':'evil.example'})[0], 403)

    def test_cross_origin_and_host_blocked(self):
        self.assertEqual(self.request('GET','/',headers={'Host':'evil.example'})[0],403)
        self.assertEqual(self.request('POST','/api/command','{}',{'Content-Type':'application/json'})[0],403)

    def test_command_validation(self):
        h={'Content-Type':'application/json','Origin':'http://'+self.server.authority,'X-SenseFusion-Command':'1'}
        self.assertEqual(self.request('POST','/api/command','{"action":"unknown"}',h)[0],400)
        self.assertEqual(self.request('POST','/api/command','{"action":"poll"}',h)[0],409)
        self.assertEqual(self.request('POST','/api/command','x'*4097,h)[0],413)

    def test_initialization_has_an_independent_progress_read_and_single_owner(self):
        from src.startup import report_startup
        from time import monotonic, sleep

        opened, release = threading.Event(), threading.Event()
        original = self.server.service.factory
        calls = []

        def factory(key):
            calls.append(key)
            report_startup('Fixture is opening recordings')
            opened.set()
            if not release.wait(3):
                raise RuntimeError('Test did not release startup')
            return original(key)

        self.server.service.factory = factory
        headers = {'Content-Type': 'application/json', 'Origin': 'http://' + self.server.authority,
                   'X-SenseFusion-Command': '1', 'X-SenseFusion-Initialization': 'ticket'}
        body = json.dumps(dict(action='start', mission='demo', paused=True))
        try:
            self.assertEqual(self.request('POST', '/api/command', body, headers)[0], 202)
            self.assertTrue(opened.wait(2))
            status, raw = self.request('GET', '/api/initialization')
            self.assertEqual(status, 200)
            ticket = json.loads(raw)['initialization']
            self.assertEqual((ticket['state'], ticket['stage']), ('loading', 'Fixture is opening recordings'))
            self.assertEqual(self.request('GET', '/api/missions')[0], 200)
            self.assertEqual(self.request('GET', '/api/status')[0], 409)
            self.assertEqual(self.request('POST', '/api/command', body, headers)[0], 202)
            conflicting = {**headers, 'X-SenseFusion-Initialization': 'other'}
            self.assertEqual(self.request('POST', '/api/command', body, conflicting)[0], 409)
            ordinary = {k: v for k, v in headers.items() if k != 'X-SenseFusion-Initialization'}
            self.assertEqual(self.request('POST', '/api/command', '{"action":"poll"}', ordinary)[0], 409)
        finally:
            release.set()
        deadline = monotonic() + 3
        while self.server.initialization.status()['state'] == 'loading' and monotonic() < deadline:
            sleep(.02)
        self.assertEqual(self.server.initialization.status()['state'], 'ready')
        runtime = json.loads(self.request('GET', '/api/status')[1])['playback']['runtime']
        self.assertEqual(runtime['state'], 'paused')
        self.assertEqual(runtime['processed_ticks'], 0)
        self.assertEqual(calls, ['demo'])

    def test_initialization_rejects_stale_clock_and_allows_new_ticket(self):
        headers = {'Content-Type': 'application/json', 'Origin': 'http://' + self.server.authority,
                   'X-SenseFusion-Command': '1', 'X-SenseFusion-Initialization': 'old',
                   'X-SenseFusion-Clock': 'stale'}
        body = json.dumps(dict(action='start', mission='demo', paused=True))
        self.assertEqual(self.request('POST', '/api/command', body, headers)[0], 202)
        self.server.mission_call(lambda: None)
        rejected = self.server.initialization.status()
        self.assertEqual(rejected['state'], 'failed')
        self.assertIn('clock changed', rejected['error'])
        del headers['X-SenseFusion-Clock']
        headers['X-SenseFusion-Initialization'] = 'retry'
        self.assertEqual(self.request('POST', '/api/command', body, headers)[0], 202)
        self.server.mission_call(lambda: None)
        self.assertEqual(self.server.initialization.status()['state'], 'ready')

    def test_incident_page_requires_exact_report_and_preserves_remaining_identities(self):
        event = dict(event_id='event:24', decision_timestamp_ns=EPOCH, location=None,
                     localization_reason='spatial_evidence_missing', uncertainty=[], reasons=[], evidence=[])
        incident = dict(latest_event=event, incident_id='track:24', track_id=24, kind='fire', semantic='fire',
                        severity='high', state='active', information_kind='observed', evidence_status='detector_supported',
                        last_seen_ns=EPOCH, reliability=.9, priority_score=20., stale_high_severity_attention=False)
        rows = [dict(incident, incident_id=f'track:{i}', track_id=i) for i in range(25)]
        self.server.service._incident_archive = dict(mission={'clock_id': 'demo-clock'}, timestamp_ns=EPOCH,
                                                    assessment_revision=4, data={'priority': {
                                                        'timestamp_ns': EPOCH, 'incidents': rows}})
        path = f'/api/incident-page?clock_id=demo-clock&timestamp={EPOCH}&revision=4&offset=24'
        status, body = self.request('GET', path)
        page = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual((page['total'], len(page['rows'])), (25, 1))
        row = page['rows'][0]
        self.assertEqual((row['id'], row['event_id'], row['event_timestamp_ns']), ('track:24', 'event:24', str(EPOCH)))
        for stale in (path.replace('revision=4', 'revision=3'), path.replace(str(EPOCH), str(EPOCH - 1)),
                      path.replace('demo-clock', 'other')):
            self.assertEqual(self.request('GET', stale)[0], 409)
        self.assertEqual(self.request('GET', path.replace('offset=24', 'offset=25'))[0], 400)

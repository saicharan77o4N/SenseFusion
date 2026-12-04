"""Portable adapter tests with actual sensor/fusion and controlled ICP."""
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from src.runtime import (MissionDefinition, MissionMode, MissionRuntime, MissionSample,
    RuntimeState, PlaybackController, browser_payload, create_simulated_runtime)
from src.runtime.simulated_source import SimulatedMissionSource
from src.runtime.navigation_source import RecordedNavigationRuntime
from src.rescue import MissionIdentity
from src.simulation import SimulatedSensors
from src.simulation.navigation import SimulatedNavigation
from src.simulation.rescue_integration import SimulatedRescueIntegration
import test_simulated_navigation as nav_fixtures
from test_simulated_navigation import ControlledOdometry


class SimulatedRuntimeTests(unittest.TestCase):
    def source(self, mission, failures=(), **kw):
        nav = SimulatedNavigation(); nav.engine.odometry = ControlledOdometry()
        sampler = nav_fixtures.SimulatedNavigationTests.source(self, failures)
        return SimulatedMissionSource(mission, sampler, SimulatedRescueIntegration(mission,navigation=nav), **kw)

    def runtime(self, failures=(), **kw):
        return RecordedNavigationRuntime(MissionDefinition('industrial_fire_37a',MissionMode.SYNTHETIC),
            lambda m:self.source(m,failures), **kw)

    def test_poll_cadence_and_identity(self):
        rt=self.runtime(); rt.start(); a=rt.poll(); b=rt.poll()
        self.assertEqual(a['last_timestamp_ns'],0); self.assertEqual(b['last_timestamp_ns'],100_000_000)
        self.assertEqual(b['current']['processed_sensor_polls'],11)
        self.assertEqual(b['current']['mission'],b['mission']); self.assertEqual(len(b['current']['sensor_deliveries']),8)
        self.assertEqual(b['time_basis'],'mission_relative_ns'); rt.stop()

    def test_no_raw_cloud_or_truth(self):
        rt=self.runtime(); rt.start(); a=rt.poll()['current']; serialized=json.dumps(a,allow_nan=False)
        for key in ('"xyz"','"body_vector_m"','"trajectory"','worker_east','worker_west'):
            self.assertNotIn(key,serialized)
        self.assertIn('synthetic_sensor_proxies_not_neural_inference',serialized)
        self.assertTrue(a['observations'][0]['perception']); rt.stop()

    def test_fresh_assessment_and_display_limit(self):
        m=MissionIdentity('industrial_fire_37a','x',True); s=self.source(m,display_cell_limit=2)
        a=s.advance(); report=s.assess(a).data
        self.assertEqual(report['timestamp_ns'],a.timestamp_ns)
        self.assertIsNone(report['preferred_candidate']); self.assertEqual(report['rescue_snapshot']['mission'],report['mission'])
        if report['ray_space']:
            self.assertLessEqual(len(report['ray_space']['hit_cells']),2)
            self.assertLessEqual(len(report['ray_space']['ray_supported_cells']),2)
        s.advance()
        with self.assertRaises(ValueError): s.assess(a)
        s.close()

    def test_return_controls_next_decision(self):
        rt=self.runtime(); rt.start(); rt.poll(); rt.request_return()
        self.assertFalse(rt.assessment_due)
        with self.assertRaises(RuntimeError): rt.assess()
        a=rt.poll(); self.assertTrue(a['current']['return_requested']); self.assertIsNone(a['pending_return_control'])
        r=rt.assess(); self.assertIsNone(r['data']['preferred_candidate'])
        rt.cancel_return(); self.assertFalse(rt.poll()['current']['return_requested']); rt.stop()

    def test_pause_step_and_restart(self):
        rt=self.runtime(); p=PlaybackController(rt,speed=None); p.start(paused=True)
        a=p.step()['runtime']; r=p.assess(force=True); self.assertEqual(r['timestamp_ns'],0)
        self.assertIsNone(p.assess()); p.resume(); p.poll(); p.pause(); p.step()
        p.restart(paused=True); b=p.step()['runtime']
        self.assertNotEqual(a['mission']['clock_id'],b['mission']['clock_id'])
        self.assertEqual(a['current']['sensor_deliveries'],b['current']['sensor_deliveries']); p.stop()

    def test_browser_timestamp_strings(self):
        rt=self.runtime(); p=PlaybackController(rt,speed=None); p.start(); p.poll(); b=browser_payload(p.poll())
        self.assertEqual(b['runtime']['last_timestamp_ns'],'100000000'); p.stop()

    def test_poll_budget(self):
        s=self.source(MissionIdentity('industrial_fire_37a','x',True),max_polls_per_tick=1)
        s.advance()
        with self.assertRaises(ValueError): s.advance()
        s.close(); self.assertIsNone(s.advance())

    def test_reject_stale_nested_assessment(self):
        s=self.source(MissionIdentity('industrial_fire_37a','x',True)); a=s.advance()
        report=s._integration.assess(s._tick); report['priority']['timestamp_ns']=1
        with patch.object(s._integration,'assess',return_value=report):
            with self.assertRaises(ValueError): s.assess(a)
        s.close()

    def test_reject_clearance_without_coverage(self):
        s=self.source(MissionIdentity('industrial_fire_37a','x',True)); a=s.advance()
        report=s._integration.assess(s._tick); report['preferred_candidate']='original'
        with patch.object(s._integration,'assess',return_value=report):
            with self.assertRaises(ValueError): s.assess(a)
        s.close()

    def test_stop_drops_live_and_releases_source(self):
        rt=self.runtime(); rt.start(); rt.poll(); source=rt._source
        self.assertIsNone(rt.stop()['current']); self.assertIsNone(source._sampler); self.assertIsNone(source._integration)
        self.assertIsNone(source.advance()); self.assertEqual(rt.state,RuntimeState.STOPPED)

    def test_foreign_mission_rejected(self):
        m=MissionIdentity('industrial_fire_37a','x',True)
        with self.assertRaises(ValueError): SimulatedMissionSource(replace(m,synthetic=False),SimulatedSensors(),SimulatedRescueIntegration(m))

    def test_factory_config_validation(self):
        rt=create_simulated_runtime(); self.assertEqual(rt.definition.mode,MissionMode.SYNTHETIC)
        with self.assertRaises(ValueError): create_simulated_runtime(display_cell_limit=0)

    def test_eof_with_short_sampler(self):
        m=MissionIdentity('industrial_fire_37a','x',True); s=self.source(m)
        sampler=s._sampler
        # Stop after the zero-time decision, without changing that decision.
        a=s.advance()
        with patch.object(sampler,'next_sample_ns',return_value=None): self.assertIsNone(s.advance())
        with self.assertRaises(ValueError): s.assess(a)
        s.close()

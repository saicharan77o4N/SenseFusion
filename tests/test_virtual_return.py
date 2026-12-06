"""Separate synthetic return validation. Survey and scan inputs are fixtures."""
from dataclasses import replace
import unittest

from test_alternative_route import scene
from test_mission_navigation import M, nav, setup
from test_spatial_coverage import fixture, NS
from src.navigation.virtual_return import VirtualReturn


class VirtualReturnTest(unittest.TestCase):
    def setup_run(self):
        controller, decision, scan, coverage = setup(obstacle=False)
        report = controller.assess(M, decision, primary_lidar=scan, coverage=coverage)
        self.assertEqual(report['preferred_candidate'], 'original')
        route = controller._planner.plan(decision, trigger=report['return_trigger'])
        preview = VirtualReturn(speed_m_s=1)
        self.assertEqual(preview.start(M, route, decision, report, lidar_observations=(scan,), coverage=coverage), (0., 0., 0.))
        return preview, coverage

    def test_fresh_survey_and_measured_arrival(self):
        preview, coverage = self.setup_run()
        pos = preview.target
        # Simulated plant follows the preceding preview target. Supply a new
        # sensor-local wall return and an independent survey attestation each tick.
        for second in range(2, 9):
            stamp = second * NS
            decision = nav(stamp, pos)
            scan, _ = fixture([(12. - pos[0], 0., 0.)], now=stamp, origin=pos)
            reports = tuple(replace(c, timestamp_ns=stamp) for c in coverage)
            target = preview.advance(decision, lidar_observations=(scan,), coverage=reports)
            if target is None:
                break
            self.assertLessEqual(target[0] - pos[0], 1.)
            pos = target
        self.assertEqual(preview.state, 'completed')
        self.assertEqual(preview.estimated_position, (6., 0., 0.))
        self.assertEqual(preview.remaining_m, 0)

    def test_insufficient_evidence_and_cancellation(self):
        route, decision, scan, _ = scene(obstacle=False)
        preview = VirtualReturn()
        self.assertIsNone(preview.start(M, route, decision, {}, lidar_observations=(scan,)))
        self.assertEqual(preview.state, 'rejected')
        preview, _ = self.setup_run()
        self.assertIsNone(preview.advance(nav(2*NS)))
        self.assertEqual(preview.state, 'suspended')
        preview, _ = self.setup_run()
        preview.cancel()
        self.assertEqual(preview.state, 'cancelled')

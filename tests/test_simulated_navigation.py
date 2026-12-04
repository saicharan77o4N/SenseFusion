"""Delivery adapter regression; controlled odometry only where geometry is not under test."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from src.sensor_health import Eligibility, RecoveryState
from src.navigation.adaptive_navigation import NavigationMode
from src.navigation.lidar_odometry import OdometryResult, OdometryStatus
from src.simulation import SimulatedSensors
from src.simulation.navigation import SimulatedNavigation
from src.simulation.sensors import NS

ROOT = Path(__file__).resolve().parents[1]


def row(result, modality):
    return next(s for s in result.item.health.sensors if s.modality == modality)


class ControlledOdometry:
    """Test fixture only: accepted local pose when eligible; no truth input."""
    def __init__(self): self.segment = -1; self.previous = False
    def process(self, item):
        obs = item.observation; scan = obs.lidar
        h = next(s for s in item.health.sensors if s.modality == 'lidar')
        good = scan is not None and h.reliability.eligibility == Eligibility.ELIGIBLE and (h.reliability.effective_score or 0)>0
        continuous = self.previous and good
        if good and not self.previous: self.segment += 1
        self.previous = good
        return OdometryResult(obs.timestamp_ns, None if scan is None else scan.sensor_id,
            None if scan is None else scan.scan_id, 'os1_lidar',
            (OdometryStatus.ACCEPTED if continuous else OdometryStatus.INITIALIZED) if good else OdometryStatus.REJECTED,
            'controlled fixture', self.segment if good else None, np.eye(4) if good else None,
            continuous, h.reliability.effective_score, None, None, {'source':'controlled fixture'})


class SimulatedNavigationTests(unittest.TestCase):
    def source(self, failures=(), rates=None):
        tmp=TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        cfg=json.loads((ROOT/'config/simulation/sensors_37b.json').read_text())
        cfg['failures']=[dict(modality=m,mode=mode,start_ns=a,end_ns=b) for m,mode,a,b in failures]
        for m, rate in (rates or {}).items(): cfg['sensors'][m]['rate_hz']=rate
        path=Path(tmp.name)/'sensors.json'; path.write_text(json.dumps(cfg))
        return SimulatedSensors(config_path=path)

    def adapter(self, **kwargs):
        nav=SimulatedNavigation(**kwargs)
        nav.engine.odometry=ControlledOdometry()
        return nav

    def replay(self, source, nav, end):
        out={}
        while (t:=source.next_sample_ns()) is not None and t<=end:
            result=nav.process(source.poll(t))
            if result is not None: out[t]=result
        return out

    def test_cadence_and_exact_imu_batches(self):
        r=self.replay(self.source(),self.adapter(),NS//2)
        self.assertEqual(list(r),list(range(0,NS//2+1,NS//10)))
        self.assertEqual(r[0].item.observation.imu_readings,())
        for t in list(r)[1:]:
            o=r[t].item.observation
            self.assertEqual([s.timestamp_ns for s in o.imu_readings],list(range(t-90_000_000,t+1,10_000_000)))
            self.assertEqual(o.previous_scan_timestamp_ns,t-NS//10)
            self.assertEqual(o.timestamp_ns,o.relative_timestamp_ns)

    def test_gps_held_not_new_and_exact_source_time(self):
        r=self.replay(self.source(),self.adapter(),NS//5)
        self.assertTrue(r[0].item.observation.gps.is_new)
        g=r[NS//10].item.observation.gps
        self.assertFalse(g.is_new); self.assertEqual(g.state,'previous'); self.assertEqual(g.age_ns,NS//10)
        self.assertEqual(g.reading.timestamp_ns,0)
        self.assertTrue(r[NS//5].item.observation.gps.is_new)

    def test_explicit_calibration_and_sparse_thresholds(self):
        nav=SimulatedNavigation()
        np.testing.assert_array_equal(nav.engine.extrinsic.imu_from_lidar,np.eye(4))
        np.testing.assert_array_equal(nav.engine.extrinsic.lidar_from_imu,np.eye(4))
        self.assertEqual(nav.monitor.config['lidar_min_points'],30)
        self.assertEqual(nav.engine.odometry.config['min_points'],30)
        self.assertFalse(nav.engine.aligner.origins_compatible)
        self.assertFalse(nav.engine.imu_assisted_icp)
        self.assertTrue(SimulatedNavigation(enable_gps_alignment=True).engine.aligner.origins_compatible)

    def test_simulated_imu_anchor_identity_and_fallback(self):
        nav=self.adapter()
        r=self.replay(self.source([('lidar','unavailable',300_000_000,600_000_000)]),nav,500_000_000)
        self.assertEqual(nav.engine.imu.anchor_sensor_id,'sim_imu')
        self.assertEqual(nav.engine.imu.source_id,'sim_imu')
        self.assertIn('imu',r[300_000_000].decision.active_sources)
        self.assertEqual(r[300_000_000].decision.state.orientation_kind,'predicted')
        self.assertEqual(r[300_000_000].decision.state.position_frame,'facility_z_up')
        self.assertNotEqual(r[300_000_000].decision.state.position_kind,'predicted')

    def test_gps_outage_and_recovery_no_held_admission(self):
        r=self.replay(self.source([('gps','unavailable',200_000_000,600_000_000)]),self.adapter(),1_800_000_000)
        for t in (200_000_000,300_000_000,500_000_000):
            self.assertIsNone(r[t].item.observation.gps.reading)
            self.assertEqual(row(r[t],'gps').reliability.eligibility,Eligibility.INELIGIBLE)
        self.assertEqual(row(r[600_000_000],'gps').reliability.recovery_state,RecoveryState.RECOVERING)
        self.assertEqual(row(r[600_000_000],'gps').reliability.effective_score,0)
        self.assertEqual(row(r[600_000_000],'gps').reliability.distinct_samples,row(r[700_000_000],'gps').reliability.distinct_samples)
        self.assertEqual(row(r[1_600_000_000],'gps').reliability.recovery_state,RecoveryState.RESTORED)

    def test_total_failure_abstains_and_new_segment(self):
        failures=[(m,'unavailable',300_000_000,700_000_000) for m in ('gps','lidar','imu')]
        # GPS has 5 Hz cadence: choose 400 ms, where all have delivered loss.
        r=self.replay(self.source(failures),self.adapter(),1_900_000_000)
        for t in (400_000_000,500_000_000,600_000_000):
            self.assertEqual(r[t].decision.mode,NavigationMode.UNAVAILABLE)
            self.assertIsNone(r[t].decision.state.position_m)
            self.assertIsNone(r[t].decision.state.orientation)
        recovered=[x.decision.state for t,x in r.items() if t>=700_000_000 and x.decision.state.segment is not None]
        self.assertTrue(recovered); self.assertGreater(recovered[0].segment,r[200_000_000].decision.state.segment)
        self.assertFalse(recovered[0].continuity)

    def test_imu_single_failed_sample_invalidates_interval(self):
        r=self.replay(self.source([('imu','unavailable',50_000_000,60_000_000)]),self.adapter(),200_000_000)
        self.assertEqual(r[100_000_000].item.observation.imu_readings,())
        self.assertTrue(r[100_000_000].item.observation.provenance['imu_interval_interrupted'])
        self.assertEqual(len(r[200_000_000].item.observation.imu_readings),10)

    def test_freeze_and_explicit_noise_are_excluded(self):
        failures=[('gps','frozen',200_000_000,400_000_000),('lidar','noise',200_000_000,300_000_000),('imu','frozen',200_000_000,300_000_000)]
        r=self.replay(self.source(failures),self.adapter(),200_000_000)[200_000_000]
        self.assertIsNone(r.item.observation.lidar); self.assertIsNone(r.item.observation.gps.reading)
        self.assertFalse(r.item.observation.imu_readings)
        self.assertEqual(dict(r.delivery_status),{'gps':'frozen','lidar':'noise','imu':'frozen'})
        self.assertEqual(r.decision.mode,NavigationMode.UNAVAILABLE)

    def test_backlog_and_repeated_poll_rejected(self):
        source=self.source(); nav=self.adapter(); p=source.poll(0); nav.process(p)
        with self.assertRaises(ValueError): nav.process(p)
        with self.assertRaises(ValueError): nav.process(source.poll(100_000_000))

    def test_foreign_payload_origin_and_timestamp_rejected(self):
        for bad in ('origin','time'):
            source=self.source(); nav=self.adapter(); p=source.poll(0)
            d=next(d for d in p.updates if d.modality=='gps'); m=d.measurement
            changed=replace(m,position_origin='foreign') if bad=='origin' else replace(m,payload=replace(m.payload,timestamp_ns=1))
            new=replace(d,measurement=changed)
            with self.assertRaises(ValueError): nav.process(replace(p,updates=tuple(new if x is d else x for x in p.updates),latest=tuple(new if x.modality=='gps' else x for x in p.latest)))
            self.assertIsNotNone(nav.process(p))

    def test_unannounced_held_change_rejected(self):
        source=self.source(); nav=self.adapter(); nav.process(source.poll(0)); p=source.poll(10_000_000)
        d=next(d for d in p.latest if d.modality=='gps')
        new=replace(d,measurement=replace(d.measurement))
        with self.assertRaises(ValueError): nav.process(replace(p,latest=tuple(new if x is d else x for x in p.latest)))
        self.assertIsNone(nav.process(p))

    def test_bounded_imu_buffer_fails_closed(self):
        r=self.replay(self.source(),self.adapter(max_imu_samples=2),100_000_000)
        self.assertFalse(r[100_000_000].item.observation.imu_readings)
        self.assertTrue(r[100_000_000].item.observation.provenance['imu_interval_interrupted'])

    def test_slow_gps_becomes_stale(self):
        r=self.replay(self.source(rates={'gps':1}),self.adapter(),400_000_000)
        self.assertEqual(r[400_000_000].item.observation.gps.state,'stale')
        self.assertEqual(row(r[400_000_000],'gps').reliability.eligibility,Eligibility.INELIGIBLE)

    def test_real_engine_without_lidar_fallback_and_abstention(self):
        # No ICP backend calls: all LiDAR deliveries unavailable. This test uses
        # the actual engine, health, IMU estimator and odometry rejection path.
        failures=[('lidar','unavailable',0,NS),('gps','unavailable',200_000_000,NS),('imu','unavailable',200_000_000,NS)]
        r=self.replay(self.source(failures),SimulatedNavigation(),300_000_000)
        self.assertEqual(r[0].decision.mode,NavigationMode.GPS_ONLY)
        self.assertEqual(r[200_000_000].decision.mode,NavigationMode.UNAVAILABLE)

    def test_fresh_bridge_deterministic_and_no_truth(self):
        a=self.replay(self.source(),self.adapter(),200_000_000); b=self.replay(self.source(),self.adapter(),200_000_000)
        for t in a:
            self.assertEqual(a[t].decision,b[t].decision)
            self.assertNotIn('truth',a[t].item.observation.provenance)
            self.assertNotIn('trajectory',a[t].item.observation.provenance)


if __name__=='__main__': unittest.main()

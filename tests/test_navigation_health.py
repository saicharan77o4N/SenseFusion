import unittest
from dataclasses import replace
import numpy as np

from src.acquisition.gps_sensor import GpsReading, GpsSelection
from src.acquisition.imu_sensor import ImuReading
from src.acquisition.lidar_sensor import LidarScan
from src.acquisition.navigation_pipeline import NavigationObservation
from src.navigation import NavigationHealthMonitor, NavigationFailureInjector, NavigationFailureInterval, NavigationFailureMode
from src.sensor_health import Eligibility, HealthState, RecoveryState


ORIGIN=1_500_000_000_000_000_000
def make(t, *, initializing=False):
    ns=int(t*1e9); stamp=ORIGIN+ns
    xyz=np.vstack((np.ones((1500,3)),np.zeros((500,3)))); xyz[:750,0]=2.
    scan=LidarScan('lidar',str(ns),stamp,ns,'lidar_frame',xyz,len(xyz),0,500,None,None,{'source':'synthetic'})
    gps=GpsReading(str(ns),stamp,ns,(t,0.,0.),1.,1.,'gps_frame','simulated',10.,42)
    imu=ImuReading(stamp,ns,(0.,0.,0.),(0.,0.,9.8))
    return NavigationObservation(scan,() if initializing else (imu,),None if initializing else stamp-10_000_000,stamp,ns,
        'initializing' if initializing else 'available',{'source':'test'},GpsSelection(gps,0,'new',True))


def row(report,modality): return next(x for x in report.sensors if x.modality==modality)


class NavigationHealthTests(unittest.TestCase):
    def test_initialization_and_zero_returns_are_not_sensor_failure(self):
        r=NavigationHealthMonitor().assess(make(0,initializing=True))
        self.assertEqual(row(r,'imu').reliability.eligibility,Eligibility.UNKNOWN)
        self.assertEqual(row(r,'imu').reliability.recovery_state,RecoveryState.NORMAL)
        self.assertEqual(row(r,'lidar').metrics['zero_xyz_points'],500)
        self.assertEqual(row(r,'lidar').metrics['reported_zero_range_returns'],500)
        self.assertEqual(row(r,'lidar').validity,HealthState.HEALTHY)

    def test_future_gps_and_nonfinite_lidar_are_ineligible(self):
        o=make(1); gps=replace(o.gps,reading=replace(o.gps.reading,timestamp_ns=o.timestamp_ns+1),age_ns=-1)
        xyz=o.lidar.xyz.copy(); xyz[0,0]=float('nan')
        o=replace(o,gps=gps,lidar=replace(o.lidar,xyz=xyz))
        r=NavigationHealthMonitor().assess(o)
        self.assertEqual(row(r,'gps').reliability.eligibility,Eligibility.INELIGIBLE)
        self.assertEqual(row(r,'lidar').metrics['nonfinite_points'],1)
        self.assertEqual(row(r,'lidar').validity,HealthState.INVALID)

    def test_repeated_content_and_repeated_poll_are_distinct(self):
        m=NavigationHealthMonitor(); first=make(1); m.assess(first)
        repeated=m.assess(first)
        self.assertEqual(row(repeated,'lidar').temporal_stability,HealthState.HEALTHY)
        second=make(2); second=replace(second,lidar=replace(second.lidar,xyz=first.lidar.xyz))
        self.assertEqual(row(m.assess(second),'lidar').temporal_stability,HealthState.DEGRADED)

    def test_imu_causal_order_and_empty_batch(self):
        o=make(1); future=replace(o.imu_readings[0],timestamp_ns=o.timestamp_ns+1)
        report=NavigationHealthMonitor().assess(replace(o,imu_readings=(future,)))
        self.assertEqual(row(report,'imu').validity,HealthState.INVALID)
        report=NavigationHealthMonitor().assess(replace(o,imu_readings=(),imu_availability='empty_interval'))
        self.assertEqual(row(report,'imu').availability,HealthState.UNAVAILABLE)

    def test_gps_stale_and_recovery_requires_distinct_measurements(self):
        m=NavigationHealthMonitor(); o=make(1); m.assess(o)
        stale=replace(make(2),gps=GpsSelection(o.gps.reading,1_000_000_000,'stale',False))
        self.assertEqual(row(m.assess(stale),'gps').freshness,HealthState.STALE)
        first=make(3); r=m.assess(first); self.assertEqual(row(r,'gps').reliability.distinct_samples,1)
        r=m.assess(first); self.assertEqual(row(r,'gps').reliability.distinct_samples,1)
        m.assess(make(3.5)); r=m.assess(make(4))
        self.assertEqual(row(r,'gps').reliability.recovery_state,RecoveryState.RESTORED)

    def test_gps_jump_is_quality_warning_not_automatic_failure(self):
        m=NavigationHealthMonitor(); m.assess(make(1)); o=make(2)
        gps=replace(o.gps,reading=replace(o.gps.reading,position_m=(1000.,0.,0.)))
        state=row(m.assess(replace(o,gps=gps)),'gps')
        self.assertEqual(state.signal_quality,HealthState.DEGRADED)
        self.assertEqual(state.reliability.eligibility,Eligibility.ELIGIBLE)
        self.assertAlmostEqual(state.reliability.base_score,.8)

    def test_gps_jump_remains_degraded_for_repeated_measurement(self):
        monitor=NavigationHealthMonitor(); monitor.assess(make(1)); o=make(2)
        gps=replace(o.gps,reading=replace(o.gps.reading,position_m=(1000.,0.,0.)))
        jump=replace(o,gps=gps)
        first=row(monitor.assess(jump),'gps')
        later=make(2.1); later=replace(later,gps=GpsSelection(gps.reading,100_000_000,'previous',False))
        repeated=row(monitor.assess(later),'gps')
        self.assertEqual((first.signal_quality,repeated.signal_quality),(HealthState.DEGRADED,HealthState.DEGRADED))
        self.assertEqual(first.reliability.base_score,repeated.reliability.base_score)
        self.assertIn('unexpected_position_jump',repeated.reasons)

    def test_gps_previous_freshness_boundaries_without_upstream_stale(self):
        for age,state in ((299_999_999,HealthState.HEALTHY),(300_000_000,HealthState.HEALTHY),(300_000_001,HealthState.STALE)):
            with self.subTest(age_ns=age):
                monitor=NavigationHealthMonitor(); original=make(1); monitor.assess(original)
                now=original.timestamp_ns+age
                later=replace(original,timestamp_ns=now,relative_timestamp_ns=original.relative_timestamp_ns+age,
                              gps=GpsSelection(original.gps.reading,age,'previous',False))
                reading=row(monitor.assess(later),'gps')
                self.assertEqual(reading.freshness,state)
                self.assertEqual(reading.reliability.eligibility,Eligibility.INELIGIBLE if state==HealthState.STALE else Eligibility.ELIGIBLE)

    def test_frozen_lidar_warning_persists_on_poll(self):
        monitor=NavigationHealthMonitor(); first=make(1); monitor.assess(first)
        second=make(2); second=replace(second,lidar=replace(second.lidar,xyz=first.lidar.xyz))
        frozen=row(monitor.assess(second),'lidar'); repeated=row(monitor.assess(second),'lidar')
        self.assertEqual((frozen.temporal_stability,repeated.temporal_stability),(HealthState.DEGRADED,HealthState.DEGRADED))
        self.assertEqual(frozen.reliability.base_score,repeated.reliability.base_score)
        self.assertIn('possible_repeated_scan_content',repeated.reasons)

    def test_lidar_all_zero_is_ineligible_partial_density_stays_eligible(self):
        o=make(1); all_zero=replace(o,lidar=replace(o.lidar,xyz=np.zeros_like(o.lidar.xyz)))
        invalid=row(NavigationHealthMonitor().assess(all_zero),'lidar')
        self.assertEqual(invalid.validity,HealthState.INVALID)
        self.assertEqual(invalid.reliability.eligibility,Eligibility.INELIGIBLE)
        xyz=np.zeros_like(o.lidar.xyz); xyz[0]=[1,2,3]
        low=row(NavigationHealthMonitor().assess(replace(o,lidar=replace(o.lidar,xyz=xyz))),'lidar')
        self.assertEqual(low.reliability.eligibility,Eligibility.ELIGIBLE)
        self.assertAlmostEqual(low.reliability.base_score,.6)

    def test_imu_filter_preserves_upstream_unavailable_invalid_and_initializing(self):
        interval=NavigationFailureInterval('imu',NavigationFailureMode.MISSING_SAMPLES,1_000_000_000,1_500_000_000)
        for upstream in ('unavailable','invalid','initializing'):
            with self.subTest(upstream=upstream):
                injector=NavigationFailureInjector((interval,)); o=make(2)
                o=replace(o,imu_availability=upstream,imu_readings=() if upstream=='initializing' else o.imu_readings,
                          previous_scan_timestamp_ns=None if upstream=='initializing' else o.previous_scan_timestamp_ns)
                result,_=injector.apply(o)
                self.assertEqual(result.imu_availability,upstream)

    def test_imu_filter_keeps_invalid_state_when_some_samples_remain(self):
        interval=NavigationFailureInterval('imu',NavigationFailureMode.MISSING_SAMPLES,1_000_000_000,1_500_000_000)
        injector=NavigationFailureInjector((interval,)); o=make(1.6)
        hidden=replace(o.imu_readings[0],timestamp_ns=ORIGIN+1_400_000_000,relative_timestamp_ns=1_400_000_000)
        o=replace(o,imu_availability='invalid',imu_readings=(hidden,o.imu_readings[0]))
        result,_=injector.apply(o)
        self.assertEqual(result.imu_availability,'invalid')
        self.assertEqual(result.imu_readings,(o.imu_readings[1],))

    def test_gps_frame_change_is_not_compared_as_a_position_jump(self):
        m=NavigationHealthMonitor(); m.assess(make(1)); o=make(2)
        gps=replace(o.gps,reading=replace(o.gps.reading,coordinate_frame='different_frame'))
        state=row(m.assess(replace(o,gps=gps)),'gps')
        self.assertEqual(state.validity,HealthState.INVALID)
        self.assertNotIn('speed_m_s',state.metrics)

    def test_replacement_lidar_gets_independent_recovery(self):
        monitor=NavigationHealthMonitor(); monitor.assess(make(1)); o=make(2)
        report=monitor.assess(replace(o,lidar=replace(o.lidar,sensor_id='replacement')))
        self.assertEqual(row(report,'lidar').sensor_id,'replacement')
        self.assertEqual(row(report,'lidar').reliability.recovery_state,RecoveryState.RECOVERING)
        self.assertEqual(row(report,'lidar').reliability.distinct_samples,1)

    def test_failure_injection_does_not_mutate_and_restores(self):
        modes=NavigationFailureMode
        injector=NavigationFailureInjector((NavigationFailureInterval('lidar',modes.REDUCED_DENSITY,1_000_000_000,2_000_000_000),
            NavigationFailureInterval('imu',modes.UNAVAILABLE,1_000_000_000,2_000_000_000)))
        source=make(1.5); original=source.lidar.xyz.copy(); altered,state=injector.apply(source)
        np.testing.assert_array_equal(source.lidar.xyz,original)
        self.assertEqual(altered.imu_availability,'unavailable')
        self.assertGreater(np.count_nonzero(original),np.count_nonzero(altered.lidar.xyz))
        restored,state=injector.apply(make(2.)); self.assertEqual(set(state.restored),{'lidar','imu'})
        self.assertEqual(restored.imu_availability,'available')

    def test_missing_sample_interval_crossing_boundary_and_manual_controls(self):
        injector=NavigationFailureInjector((NavigationFailureInterval('imu',NavigationFailureMode.MISSING_SAMPLES,1_000_000_000,1_500_000_000),))
        o=make(1.6); old=replace(o.imu_readings[0],timestamp_ns=ORIGIN+1_400_000_000,relative_timestamp_ns=1_400_000_000)
        o=replace(o,previous_scan_timestamp_ns=ORIGIN+1_300_000_000,imu_readings=(old,o.imu_readings[0]))
        altered,_=injector.apply(o); self.assertEqual(len(altered.imu_readings),1)
        injector.disable('gps',1_600_000_000); altered,_=injector.apply(o); self.assertIsNone(altered.gps.reading)
        injector.enable('gps',1_600_000_000); restored,state=injector.apply(o); self.assertIsNotNone(restored.gps.reading); self.assertIn('gps',state.restored)

    def test_restored_imu_batch_cannot_expose_disconnection_samples(self):
        injector=NavigationFailureInjector()
        injector.disable('imu',1_000_000_000); injector.enable('imu',1_500_000_000)
        o=make(1.6); old=replace(o.imu_readings[0],timestamp_ns=ORIGIN+1_400_000_000,relative_timestamp_ns=1_400_000_000)
        o=replace(o,previous_scan_timestamp_ns=ORIGIN+1_300_000_000,imu_readings=(old,o.imu_readings[0]))
        restored,_=injector.apply(o)
        self.assertEqual(tuple(s.timestamp_ns for s in restored.imu_readings),(o.timestamp_ns,))


if __name__=='__main__': unittest.main()

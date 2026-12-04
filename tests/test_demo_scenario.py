"""Demo configuration regressions, separate from actual ICP evaluation."""
from pathlib import Path
import unittest
from src.simulation import FacilityEnvironment, SimulatedSensors
from src.simulation.sensors import NS

ROOT=Path(__file__).resolve().parents[1]
ENV=ROOT/'config/simulation/industrial_fire_demo_37d.json'
SENSORS=ROOT/'config/simulation/sensors_demo_37d.json'

class DemoScenarioTests(unittest.TestCase):
    def test_distinct_mission_and_valid_geometry(self):
        demo=FacilityEnvironment(ENV); base=FacilityEnvironment()
        self.assertNotEqual(demo.mission_id,base.mission_id)
        self.assertEqual(demo.duration_ns,50*NS)
        self.assertEqual(demo.snapshot().drone,base.snapshot().drone)
        self.assertEqual(demo.advance_to(50*NS).drone,base.advance_to(50*NS).drone)

    def test_initial_visible_person_and_fire_ranges(self):
        a=SimulatedSensors(FacilityEnvironment(ENV),SENSORS).poll(0)
        b=SimulatedSensors(FacilityEnvironment(ENV),SENSORS).poll(0)
        def ranges(p):return next(d.measurement.target_ranges for d in p.latest if d.modality=='rgb')
        self.assertEqual(ranges(a),ranges(b))
        self.assertEqual({c.semantic for c in ranges(a)},{'person','fire'})
        self.assertTrue(all(c.body_vector_m[0]>0 for c in ranges(a)))

    def test_local_exposure_and_dynamic_debris(self):
        env=FacilityEnvironment(ENV)
        frame=env.advance_to(30*NS)
        regions=frame.regions_at(frame.drone.position_m)
        self.assertTrue(any(r.kind=='gas' and r.value>=25 for r in regions))
        self.assertTrue(any(r.kind=='temperature' and r.value>=60 for r in regions))
        self.assertFalse(frame.occupied((10.,3.,2.)))
        self.assertTrue(env.advance_to(35*NS).occupied((10.,3.,2.)))
        self.assertFalse(env.snapshot().occupied((10.,8.,2.)))

    def test_failure_schedule_and_recovery(self):
        sensor=SimulatedSensors(FacilityEnvironment(ENV),SENSORS)
        results={};times={3*NS,5*NS,30*NS,31*NS,32*NS,34*NS,38*NS,42*NS,44*NS}
        while (t:=sensor.next_sample_ns()) is not None and t<=44*NS:
            poll=sensor.poll(t)
            if t in times:results[t]={d.modality:d for d in poll.latest}
        for a,b,m,mode in [(3,5,'rgb','blackout'),(30,31,'thermal','unavailable'),(32,34,'gas','unavailable'),(34,38,'gps','unavailable'),(42,44,'gps','unavailable'),(42,44,'lidar','unavailable'),(42,44,'imu','unavailable')]:
            self.assertEqual(results[a*NS][m].status,mode)
            self.assertTrue(results[b*NS][m].restored)
            self.assertEqual(results[b*NS][m].status,'current')

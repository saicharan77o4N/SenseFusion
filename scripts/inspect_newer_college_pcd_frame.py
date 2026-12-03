"""Compare organized PCD azimuth/altitude against Ouster beam geometry hypotheses."""
import json
from pathlib import Path
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
cal=json.loads((ROOT/'data/trajectories/newer_college/calibration/beam_intrinsics.json').read_text())
dtype=np.dtype([('x','<f4'),('y','<f4'),('z','<f4'),('intensity','<f4'),('t','<u4'),
                ('reflectivity','<u2'),('ring','u1'),('noise','<u2'),('range','<u4')])
reports=[]
for p in sorted((ROOT/'data/lidar/newer_college').glob('*.pcd'))[:3]:
    payload=p.read_bytes().split(b'DATA binary\n',1)[1]
    points=np.frombuffer(payload[:65536*dtype.itemsize],dtype=dtype)
    ring=points['ring'].astype(int); col=np.arange(len(points))//64
    valid=(points['range']>2000)&(ring<64)&np.isfinite(points['x'])&np.isfinite(points['y'])&np.isfinite(points['z'])
    a=points[valid]; ring=ring[valid]; col=col[valid]
    # Ouster LUT: lidar azimuth = -column angle - per-beam azimuth; sensor adds pi.
    predicted=-2*np.pi*col/1024-np.deg2rad(np.asarray(cal['beam_azimuth_angles'])[ring])
    observed=np.arctan2(a['y'],a['x'])
    wrapped=np.arctan2(np.sin(observed-predicted),np.cos(observed-predicted))
    error_l=np.abs(np.rad2deg(wrapped)); error_s=180-error_l
    # Range-offset and beam-origin effects remain; compare z after a 36.18 mm shift.
    expected_z=a['range']*.001*np.sin(np.deg2rad(np.asarray(cal['beam_altitude_angles'])[ring]))
    dz=a['z']-expected_z
    reports.append({'file':p.name,'valid_points':int(len(a)),
                    'lidar_azimuth_error_median_deg':float(np.median(error_l)),
                    'sensor_azimuth_error_median_deg':float(np.median(error_s)),
                    'z_minus_range_altitude_median_m':float(np.median(dz)),
                    'z_residual_lidar_median_abs_m':float(np.median(np.abs(dz))),
                    'z_residual_sensor_median_abs_m':float(np.median(np.abs(dz-.03618)))})
out=ROOT/'docs/PCD_FRAME_GEOMETRY_RESULTS.json'
out.write_text(json.dumps({'assumptions':['column-major 64 rings','column zero corresponds to Ouster encoder zero','beam calibration belongs to these scans','range is millimetres; beam-origin offset is ignored'],
                           'interpretation':'Geometric evidence only; not proof of export software or header frame.', 'scans':reports},indent=2),encoding='utf-8')
print(json.dumps(reports,indent=2))

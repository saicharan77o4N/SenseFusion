"""Rotation-only causal IMU prior for current-to-previous LiDAR ICP."""
import math
import numpy as np

from src.sensor_health import Eligibility
from .imu_motion import rotation_valid, so3_exp, vector
from .lidar_odometry import valid_transform


def gyro_icp_initial_transform(item,extrinsic,gyro_bias,max_gap_ns):
    """Return a rotation-only source-to-target guess, or None on any gap.

    Right-endpoint rates integrate each sample interval; the final valid rate
    is held to scan time. No future IMU sample or translation is used.
    """
    try:
        obs=item.observation; now=obs.timestamp_ns; start=obs.previous_scan_timestamp_ns
        samples=obs.imu_readings; health=item.health
        if (type(now) is not int or type(start) is not int or start>=now or type(max_gap_ns) is not int or max_gap_ns<=0 or
                health is None or health.timestamp_ns!=now or obs.imu_availability!='available' or not samples or
                obs.lidar is None or obs.lidar.coordinate_frame!='os1_lidar' or obs.lidar.timestamp_ns!=now): return None
        matches=[s for s in health.sensors if s.modality=='imu' and s.decision_timestamp_ns==now]
        if len(matches)!=1: return None
        rel=matches[0].reliability; score=rel.effective_score
        if (rel.eligibility!=Eligibility.ELIGIBLE or isinstance(score,bool) or not isinstance(score,(int,float)) or
                not math.isfinite(score) or not 0<score<=1): return None
        times=[s.timestamp_ns for s in samples]
        if (matches[0].measurement_timestamp_ns!=times[-1] or any(type(t) is not int or not start<t<=now for t in times) or
                any(a>=b for a,b in zip(times,times[1:])) or
                any(b-a>max_gap_ns for a,b in zip([start]+times,times+[now])) or
                any(s.sensor_id!=matches[0].sensor_id or type(s.relative_timestamp_ns) is not int or
                    s.relative_timestamp_ns!=s.timestamp_ns-(now-obs.relative_timestamp_ns) for s in samples)): return None
        extr=np.asarray(extrinsic.imu_from_lidar,dtype=float); inverse=np.asarray(extrinsic.lidar_from_imu,dtype=float)
        if not valid_transform(extr) or not valid_transform(inverse) or not np.allclose(extr@inverse,np.eye(4),atol=1e-6): return None
        r_il=extr[:3,:3]
        if not rotation_valid(r_il): return None
        bias=vector(gyro_bias); rotation=np.eye(3); previous=start
        for sample in samples:
            omega=vector(sample.angular_velocity_rad_s)-bias
            vector(sample.acceleration_m_s2)
            rotation=rotation@so3_exp(omega*((sample.timestamp_ns-previous)/1e9)); previous=sample.timestamp_ns
        rotation=rotation@so3_exp(omega*((now-previous)/1e9))
        result=np.eye(4)
        # R_prevL_currentL = R_LI R_prevI_currentI R_IL.
        result[:3,:3]=r_il.T@rotation@r_il
        return result
    except (AttributeError,TypeError,ValueError,OverflowError,IndexError):
        return None

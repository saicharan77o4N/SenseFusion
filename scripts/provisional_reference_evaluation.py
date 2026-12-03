"""Evaluation-only nominal Xacro chain and reference-trajectory comparison."""
import csv
import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET
import numpy as np

ROOT=Path(__file__).resolve().parents[1]


def transform(xyz,rpy=(0,0,0)):
    x,y,z=map(float,xyz); roll,pitch,yaw=map(float,rpy)
    if not np.isfinite([x,y,z,roll,pitch,yaw]).all(): raise ValueError('Nonfinite rigid transform')
    cr,sr=math.cos(roll),math.sin(roll); cp,sp=math.cos(pitch),math.sin(pitch); cy,sy=math.cos(yaw),math.sin(yaw)
    rx=np.array([[1,0,0],[0,cr,-sr],[0,sr,cr]]); ry=np.array([[cp,0,sp],[0,1,0],[-sp,0,cp]]); rz=np.array([[cy,-sy,0],[sy,cy,0],[0,0,1]])
    out=np.eye(4); out[:3,:3]=rz@ry@rx; out[:3,3]=[x,y,z]; return out


def optical_to_base():
    """Optical x-right, y-down, z-forward into robotic x-forward, y-left, z-up."""
    t=np.eye(4); t[:3,:3]=[[0,0,1],[-1,0,0],[0,-1,0]]; return t


def quaternion(q):
    q=np.asarray(q,dtype=float)
    if q.shape!=(4,) or not np.isfinite(q).all(): raise ValueError('Invalid quaternion')
    n=np.linalg.norm(q)
    if n==0 or abs(n-1)>1e-3: raise ValueError('Invalid quaternion norm')
    x,y,z,w=q/n
    return np.array([[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],
                     [2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],
                     [2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]])


def _triple(text,substitutions=None):
    substitutions=substitutions or {}; values=[]
    for term in text.split():
        if term in substitutions: values.append(substitutions[term])
        elif term=='${pi}': values.append(math.pi)
        else: values.append(float(term))
    if len(values)!=3: raise ValueError('Expected three Xacro values')
    return values


def xacro_chain(root=ROOT):
    standalone=ET.parse(root/'outputs/frontier_description/urdf/frontier_standalone.urdf.xacro').getroot()
    frontier=ET.parse(root/'outputs/frontier_description/urdf/frontier.urdf.xacro').getroot()
    ouster=ET.parse(root/'outputs/ouster_example/ouster_description/urdf/ouster.urdf.xacro').getroot()
    ns={'x':'http://www.ros.org/wiki/xacro'}
    arg=standalone.find("x:arg[@name='ouster_rotation']",ns)
    if arg is None or arg.get('default')!="'${-pi/4}'": raise ValueError('Unrecognized Ouster mount yaw')
    base=standalone.find('x:frontier_device/origin',ns)
    sensor=frontier.find('.//x:os_device/origin',ns)
    lidar=ouster.find(".//joint[@name='ouster_sensor_to_lidar']/origin")
    imu=ouster.find(".//joint[@name='ouster_sensor_to_imu']/origin")
    if any(x is None for x in (base,sensor,lidar,imu)): raise ValueError('Missing required Xacro origin')
    base_mount=transform(_triple(base.get('xyz')),_triple(base.get('rpy')))
    mount_sensor=transform(_triple(sensor.get('xyz')),_triple(sensor.get('rpy'),{'${ouster_rotation}':-math.pi/4}))
    sensor_lidar=transform(_triple(lidar.get('xyz')),_triple(lidar.get('rpy')))
    sensor_imu=transform(_triple(imu.get('xyz')),_triple(imu.get('rpy')))
    return {'base_from_mount':base_mount,'mount_from_sensor':mount_sensor,'sensor_from_lidar':sensor_lidar,'sensor_from_imu':sensor_imu,
            'base_from_lidar':base_mount@mount_sensor@sensor_lidar,'base_from_imu':base_mount@mount_sensor@sensor_imu,
            'imu_from_lidar':np.linalg.inv(sensor_imu)@sensor_lidar,'lidar_from_imu':np.linalg.inv(sensor_lidar)@sensor_imu}


def pose_error(reference,estimated):
    delta=np.linalg.inv(reference)@estimated
    return float(np.linalg.norm(delta[:3,3])),float(math.acos(np.clip((np.trace(delta[:3,:3])-1)/2,-1,1)))


def check_pose(p):
    if not isinstance(p,np.ndarray) or p.shape!=(4,4) or not np.isfinite(p).all() or not np.allclose(p[3],[0,0,0,1],atol=1e-6): raise ValueError('Invalid pose')
    r=p[:3,:3]
    if not np.allclose(r.T@r,np.eye(3),atol=1e-5) or abs(np.linalg.det(r)-1)>1e-5: raise ValueError('Invalid pose rotation')


def trajectory_metrics(ref,est):
    if len(ref)!=len(est) or len(ref)<2: raise ValueError('Need matching trajectories')
    for p in (*ref,*est): check_pose(p)
    # No fitted alignment: the first reference LiDAR pose defines the estimated segment's origin.
    aligned=[ref[0]@np.linalg.inv(est[0])@x for x in est]
    absolute=[pose_error(r,e) for r,e in zip(ref,aligned)]
    relative=[pose_error(np.linalg.inv(ref[i-1])@ref[i],np.linalg.inv(aligned[i-1])@aligned[i]) for i in range(1,len(ref))]
    def rmse(xs): return float(np.sqrt(np.mean(np.square(xs))))
    def path_length(xs): return float(sum(np.linalg.norm(b[:3,3]-a[:3,3]) for a,b in zip(xs,xs[1:])))
    return {'matched':len(ref),'absolute_translation_rmse_m':rmse([x[0] for x in absolute]),
            'absolute_rotation_rmse_rad':rmse([x[1] for x in absolute]),
            'relative_translation_rmse_m':rmse([x[0] for x in relative]),'relative_rotation_rmse_rad':rmse([x[1] for x in relative]),
            'estimated_endpoint_displacement_m':float(np.linalg.norm(aligned[-1][:3,3]-aligned[0][:3,3])),
            'reference_endpoint_displacement_m':float(np.linalg.norm(ref[-1][:3,3]-ref[0][:3,3])),
            'estimated_path_length_m':path_length(aligned),'reference_path_length_m':path_length(ref),
            'aligned_positions':[x[:3,3].tolist() for x in aligned],'reference_positions':[x[:3,3].tolist() for x in ref]}


def load_reference(path):
    rows={}; previous=None
    with Path(path).open(newline='',encoding='utf-8-sig') as f:
        for row in csv.DictReader(f):
            sec=int(row['#sec']); ns=int(row['nsec'])
            if sec<0 or not 0<=ns<1_000_000_000: raise ValueError('Invalid reference timestamp')
            stamp=sec*1_000_000_000+ns
            if previous is not None and stamp<=previous: raise ValueError('Reference timestamps must increase')
            previous=stamp
            t=np.eye(4); t[:3,:3]=quaternion([float(row[k]) for k in ('qx','qy','qz','qw')]); t[:3,3]=[float(row[k]) for k in ('x','y','z')]
            rows[stamp]=t
    return rows

"""Compact operator views of the current navigation decision and assessment."""
from math import isfinite


def reference(row):
    return row.get('coordinate_frame'), row.get('position_origin'), row.get('segment')


def _reference(frame, origin, segment):
    return dict(frame=frame, origin=origin, segment=segment)


def project_navigation(current, now):
    nav = current.get('navigation')
    if nav is None:
        return None
    state = nav['state']
    has_position = state['position_m'] is not None and state['position_frame'] and state['position_origin']
    ref = _reference(state['position_frame'], state['position_origin'], state['segment']) if has_position else None
    timestamp = state['position_timestamp_ns']
    position = state['position_m'] if has_position and type(timestamp) is int and 0 <= timestamp <= now else None
    orientation_available = state['orientation'] is not None and state['orientation_timestamp_ns'] == now
    orientation = (state['orientation'] if position is not None and timestamp == now and orientation_available
                   and state['orientation_frame'] == ref['frame'] else None)
    lidar = next((row for row in (current.get('health') or {}).get('sensors', ()) if row['modality'] == 'lidar'), None)
    return dict(reference=ref if position is not None else None, position=position,
                position_timestamp_ns=timestamp if position is not None else None,
                position_kind=state['position_kind'], orientation=orientation,
                orientation_available=orientation_available, orientation_frame=state['orientation_frame'],
                orientation_withheld_reason='uncertainty_limit' if 'orientation_uncertainty_limit' in nav.get('reasons', ()) else None,
                position_uncertainty_m=state['position_uncertainty_m'], orientation_uncertainty_rad=state['orientation_uncertainty_rad'],
                continuity=state['continuity'], mode=nav['mode'], sources=nav['active_sources'],
                gps_status=current['gps_status'], return_requested=current['return_requested'],
                return_trigger=current['return_trigger'], scan_available=bool(current.get('scan') and lidar and
                    lidar['measurement_timestamp_ns'] == now and lidar['reliability']['eligibility'] == 'eligible'
                    and lidar['reliability']['effective_score']))


def project_spatial_report(data, now, mission, scenario=None):
    if 'navigation' not in data:
        return None
    frame = data.get('spatial_reference')
    compatible = frame is not None and frame['mission'] == mission
    point_frame = reference(frame) if compatible else None
    rays = data.get('ray_space')
    coverage = None
    if compatible and rays and rays.get('available') and rays['mission'] == mission and (
            rays['timestamp_ns'] == now and reference(rays) == point_frame):
        coverage = dict(grid_origin=rays['grid_origin_m'], voxel_size=rays['voxel_size_m'],
                        hits=rays['hit_cells'][:256], supported=rays['ray_supported_cells'][:256])
    trajectory = []
    for row in data['trajectory']['waypoints'][-256:]:
        if compatible and reference(row) == point_frame and row['decision_timestamp_ns'] <= now:
            trajectory.append(dict(id=row['waypoint_id'], previous=row['previous_waypoint_id'], position=row['position_m'],
                timestamp_ns=row['position_timestamp_ns'], kind=row['position_kind']))
    routes = []
    for name, route, impact in (
            ('original', data['original_route'], data['original_impact']),
            ('alternative', (data['alternative'] or {}).get('candidate'), data['alternative_impact'])):
        if route is None or route['decision_timestamp_ns'] != now:
            continue
        waypoints = route['waypoints']
        points = [w['position_m'] for w in waypoints[:256]] if compatible and all(
            reference(w) == point_frame and w['position_timestamp_ns'] <= now for w in waypoints) else []
        validation = (impact or {}).get('validation') or {}
        reasons = tuple(dict.fromkeys((*route['reasons'], *validation.get('reasons', ()))))
        routes.append(dict(name=name, kind=route['status'], status=impact['status'] if impact and points else 'unknown',
                           points=points, distance=route['distance_m'], reasons=reasons[:8],
                           truncated=len(waypoints) > len(points) if points else False))
    zones = []
    impact = data['original_impact']
    if compatible and impact:
        for zone in impact['accepted_zones'][:24]:
            if reference(zone) == point_frame and 0 <= zone['timestamp_ns'] <= now:
                zones.append(dict(center=zone['center_m'], radius=zone['radius_m'], severity=zone['severity'],
                                  timestamp_ns=zone['timestamp_ns']))
    scan = data.get('display_scan')
    if scan and (scan['timestamp_ns'] != now or (not scan['sensor_local'] and
            (not compatible or tuple(scan['reference'][key] for key in ('frame', 'origin', 'segment')) != point_frame))):
        scan = None
    alternative = data['alternative']
    return dict(reference=_reference(*point_frame) if compatible else None, trajectory=trajectory,
                routes=routes, zones=zones, scan=scan, coverage=coverage, scenario=scenario,
                alternative=None if alternative is None else dict(status=alternative['status'],
                    reasons=alternative.get('reasons', ())[:8]))


def scenario_reference(config, *, footage_aligned=False):
    """Static start-of-run facility geometry in a separate, unregistered frame."""
    from src.simulation import FacilityEnvironment
    if footage_aligned:
        from src.runtime.ignite_navigation import IgniteEnvironment
        frame = IgniteEnvironment(config).snapshot()
    else:
        frame = FacilityEnvironment(config).snapshot()
    return dict(frame='facility_z_up', origin='facility_origin', timestamp_ns=frame.timestamp_ns,
                boxes=[dict(id=obstacle.id, minimum=obstacle.box.minimum_m, maximum=obstacle.box.maximum_m)
                       for obstacle in frame.obstacles[:128]
                       if all(isfinite(value) for value in (*obstacle.box.minimum_m, *obstacle.box.maximum_m))])

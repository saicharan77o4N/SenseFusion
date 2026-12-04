"""Step 33D.2 comparison on recorded replays and a controlled corridor."""

import json
import math
import os
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path
from time import perf_counter_ns

os.environ.setdefault("OMP_NUM_THREADS", "1")
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.acquisition.lidar_sensor import LidarScan
from src.acquisition.mission_loader import build_pipeline
from src.navigation import (
    AdaptiveNavigationEngine, HazardZone, LidarEvidence, LocalizedSensorPose,
    NavigationDecision, NavigationFailureInjector, NavigationFailureInterval,
    NavigationFailureMode, NavigationHealthPipeline, NavigationHealthReport,
    NavigationMode, NavigationReliability, NavigationSensorHealth, NavigationState,
    ReturnPlanner, ReturnRouteRequests, ReturnStatus, RouteValidator, SpatialCoverage,
    TrajectoryCache,
)
from src.sensor_health import Eligibility, HealthState, RecoveryState


START, END = 2_000_000_000, 4_000_000_000
MISSIONS = {"newer_college_01": True, "newer_college_extended_12_23": False}
SCENARIOS = {
    "clean": (),
    "gps_loss": ("gps",),
    "lidar_loss": ("lidar",),
    "simultaneous_loss": ("gps", "lidar", "imu"),
}


def elapsed_ms(start):
    return (perf_counter_ns() - start) / 1e6


class TimedTrajectoryCache(TrajectoryCache):
    def observe(self, decision):
        started = perf_counter_ns()
        waypoint = super().observe(decision)
        self.last_observe_ms = elapsed_ms(started)
        return waypoint


def distribution(values):
    values = [v for v in values if v is not None]
    if not values:
        return None
    return {
        "n": len(values), "min": min(values), "median": float(np.median(values)),
        "p95": float(np.percentile(values, 95)), "max": max(values),
    }


def naive_route(cache, decision):
    """Reverse the same sampled positions, ignoring link and localization metadata."""
    state = decision.state
    stored = cache.waypoints()
    if state.position_m is None or not stored:
        return {"status": "rejected", "distance_m": None, "waypoints": 0,
                "reasons": ["current_position_unavailable"], "unsupported_links": {}}
    points = list(reversed(stored))
    distances = [math.dist(a.position_m, b.position_m) for a, b in zip(points, points[1:])]
    issues = Counter()
    for newer, older in zip(points, points[1:]):
        if newer.previous_waypoint_id != older.waypoint_id:
            issues["missing_predecessor_link"] += 1
        if (newer.coordinate_frame, newer.position_origin, newer.segment) != (
                older.coordinate_frame, older.position_origin, older.segment):
            issues["incompatible_frame_origin_or_segment"] += 1
    current_stored = points[0].decision_timestamp_ns == state.timestamp_ns
    if not current_stored:
        tail = points[0]
        distances.insert(0, math.dist(state.position_m, tail.position_m))
        if state.continuity is not True or cache.attachment_for(decision) is None:
            issues["missing_predecessor_link"] += 1
        if (state.position_frame, state.position_origin, state.segment) != (
                tail.coordinate_frame, tail.position_origin, tail.segment):
            issues["incompatible_frame_origin_or_segment"] += 1
    if not points[-1].mission_start:
        return {"status": "rejected", "distance_m": None, "waypoints": 0,
                "reasons": ["mission_start_not_observed"], "unsupported_links": {}}
    return {"status": "complete_candidate", "distance_m": sum(distances),
            "waypoints": len(points) + int(not current_stored), "reasons": [],
            "unsupported_links": dict(issues)}


def route_row(route):
    return {"status": route.status.value, "distance_m": route.distance_m,
            "waypoints": len(route.waypoints), "reasons": route.reasons,
            "max_position_uncertainty_m": route.max_position_uncertainty_m}


def scan_evidence(scan, health, decision):
    state = decision.state
    if (scan is None or state.position_m is None or state.orientation is None or
            state.position_uncertainty_m is None or state.orientation_uncertainty_rad is None):
        return ()
    transform = np.eye(4)
    transform[:3, :3] = state.orientation
    transform[:3, 3] = state.position_m
    pose = LocalizedSensorPose(
        state.timestamp_ns, state.position_frame, state.segment, state.position_origin,
        transform, state.position_uncertainty_m, state.orientation_uncertainty_rad, True,
        "published adaptive navigation pose",
    )
    return (LidarEvidence(scan.scan_id, scan, health, pose),)


def summarize(rows):
    arms = {}
    for arm in ("naive", "continuity_aware"):
        routes = [row[arm] for row in rows]
        arms[arm] = {
            "routes": dict(Counter(r["status"] for r in routes)),
            "distance_m_by_status_excluding_unsupported_links": {
                status.value: distribution([r["distance_m"] for r in routes
                    if r["status"] == status.value and not r.get("unsupported_links")])
                for status in (ReturnStatus.COMPLETE, ReturnStatus.PARTIAL)
            },
            "reasons": dict(Counter(reason for r in routes for reason in r["reasons"])),
        }
    return {
        "ticks": len(rows),
        "position_unavailable": sum(r["position_m"] is None for r in rows),
        "discontinuous_positions_excluding_initial_tick": sum(
            r["position_m"] is not None and not r["continuity"] and r["tick"] > 0 for r in rows),
        "cache_boundaries": dict(Counter(r["cache_break"] for r in rows if r["cache_break"])),
        "peak_waypoints": max((r["cache_size"] for r in rows), default=0),
        "peak_recent_decisions": max((r["recent_decisions"] for r in rows), default=0),
        "gps_healthy_ticks": sum(r["gps_healthy"] for r in rows),
        "eligible_sensor_ticks": dict(Counter(
            name for r in rows for name, score in r["sensor_scores"].items() if score is not None and score > 0)),
        "automatic_events": dict(Counter(r["automatic_event"] for r in rows if r["automatic_event"])),
        **arms,
        "naive_routes_with_unsupported_links": sum(bool(r["naive"]["unsupported_links"]) for r in rows),
        "naive_routes_crossing_incompatible_coordinates": sum(
            "incompatible_frame_origin_or_segment" in r["naive"]["unsupported_links"] for r in rows),
        "evidence_aware": {
            "routes": dict(Counter(r["validation"]["status"] for r in rows)),
            "segments": dict(Counter(status for r in rows for status in r["validation"]["segments"])),
            "reasons": dict(Counter(reason for r in rows for reason in r["validation"]["reasons"])),
        },
        "latency_ms": {
            key: distribution([r["latency_ms"][key] for r in rows])
            for key in ("navigation", "cache_observe", "cache_and_naive_reverse", "cache_and_continuity_planning",
                        "validation_with_evidence", "cache_planning_and_validation")
        },
    }


def recorded(mission, scenario, gps_configured):
    intervals = [NavigationFailureInterval(m, NavigationFailureMode.UNAVAILABLE, START, END)
                 for m in SCENARIOS[scenario] if m != "gps" or gps_configured]
    injector = NavigationFailureInjector(intervals) if intervals else None
    cache = TimedTrajectoryCache()
    requests = ReturnRouteRequests(ReturnPlanner(cache, mission_start_confirmed=True))
    validator = RouteValidator()
    engine = AdaptiveNavigationEngine()
    rows = []
    ever_healthy = False
    with NavigationHealthPipeline(build_pipeline(ROOT / "config" / "missions" / f"{mission}.json"),
                                  injector=injector) as pipeline:
        while (item := pipeline.read()) is not None:
            started = perf_counter_ns()
            decision = engine.process(item)
            navigation_ms = elapsed_ms(started)

            started = perf_counter_ns()
            route = requests.process(decision, item.health, manual=True)
            planning_ms = elapsed_ms(started)

            started = perf_counter_ns()
            naive = naive_route(cache, decision)
            naive_ms = elapsed_ms(started)

            state = decision.state
            started = perf_counter_ns()
            validation = validator.validate(
                route, decision, state.timestamp_ns,
                lidar_observations=scan_evidence(item.observation.lidar, item.health, decision),
            )
            validation_ms = elapsed_ms(started)
            gps = next(sensor for sensor in item.health.sensors if sensor.modality == "gps")
            healthy = (gps.availability, gps.freshness, gps.validity) == (HealthState.HEALTHY,) * 3
            automatic_event = None
            if route.trigger == "manual_and_gps_failure":
                if not gps_configured:
                    automatic_event = "absent_from_mission_start"
                else:
                    automatic_event = "loss_after_healthy" if ever_healthy else "unavailable_before_healthy"
            ever_healthy |= healthy

            waypoints = cache.waypoints()
            tail = waypoints[-1] if waypoints else None
            rows.append({
                "tick": len(rows), "relative_ns": item.observation.relative_timestamp_ns,
                "timestamp_ns": state.timestamp_ns, "position_m": state.position_m,
                "frame": state.position_frame, "origin": state.position_origin, "segment": state.segment,
                "position_kind": state.position_kind, "continuity": state.continuity,
                "navigation_reasons": decision.reasons, "gps_healthy": healthy,
                "sensor_scores": dict(decision.reliability),
                "automatic_event": automatic_event, "trigger": route.trigger,
                "cache_size": len(waypoints), "recent_decisions": len(cache.recent_decisions()),
                "cache_break": tail.break_reason if tail and tail.decision_timestamp_ns == state.timestamp_ns else None,
                "naive": naive, "continuity_aware": route_row(route),
                "validation": {"status": validation.status.value, "reasons": validation.reasons,
                               "segments": [s.status.value for s in validation.segments],
                               "blocked_segments": validation.blocked_segments,
                               "coverage": validation.evidence_coverage,
                               "minimum_observed_clearance_m": validation.minimum_observed_clearance_m},
                "latency_ms": {"navigation": navigation_ms, "cache_observe": cache.last_observe_ms,
                               "cache_and_naive_reverse": cache.last_observe_ms + naive_ms,
                               "cache_and_continuity_planning": planning_ms,
                               "validation_with_evidence": validation_ms,
                               "cache_planning_and_validation": planning_ms + validation_ms},
            })
    phases = {
        "before": [r for r in rows if r["relative_ns"] < START],
        "window": [r for r in rows if START <= r["relative_ns"] < END],
        "after": [r for r in rows if r["relative_ns"] >= END],
    }
    return {"gps_configured": gps_configured, "injected_modalities": [i.modality for i in intervals],
            "summary": summarize(rows), "phases": {k: summarize(v) for k, v in phases.items()},
            "ticks": rows, "cache": cache.to_dict()}


def synthetic_decision(timestamp, x, *, continuity):
    state = NavigationState(
        timestamp_ns=timestamp, position_m=(x, 0., 0.), position_frame="lidar_segment_0",
        position_timestamp_ns=timestamp, orientation=((1., 0., 0.), (0., 1., 0.), (0., 0., 1.)),
        orientation_frame="lidar_segment_0", orientation_timestamp_ns=timestamp, velocity_m_s=None,
        segment=0, position_uncertainty_m=.1, orientation_uncertainty_rad=0.,
        continuity=continuity, position_kind="measurement_derived",
        orientation_kind="measurement_derived", position_origin="lidar_origin",
    )
    return NavigationDecision(state, NavigationMode.LIDAR_ONLY, ("lidar",), (), None, False,
                              (), ("controlled synthetic localization",))


def synthetic_scan(decision, world_point, *, evidence_id="synthetic_scan"):
    stamp = decision.state.timestamp_ns
    xyz = np.array([world_point], dtype=float) - decision.state.position_m
    scan = LidarScan("lidar", evidence_id, stamp, stamp - 1_000_000_000, "os1_lidar", xyz,
                     len(xyz), 0, 0, tuple(xyz[0]), tuple(xyz[0]), {"source": "synthetic"})
    healthy = HealthState.HEALTHY
    reliability = NavigationReliability(Eligibility.ELIGIBLE, 1., RecoveryState.NORMAL, 1., 1., 3, stamp)
    health = NavigationSensorHealth("lidar", "lidar", stamp, stamp, 0, healthy, healthy,
                                    healthy, healthy, healthy, {}, (), {}, reliability)
    report = NavigationHealthReport(stamp, scan.relative_timestamp_ns, (health,))
    return scan_evidence(scan, report, decision)[0]


def synthetic():
    cache = TrajectoryCache()
    planner = ReturnPlanner(cache, mission_start_confirmed=True)
    past = synthetic_decision(2_000_000_000, 1., continuity=True)
    now = 4_000_000_000
    current = synthetic_decision(now, 2., continuity=True)
    for decision in (synthetic_decision(1_000_000_000, 0., continuity=False), past, current):
        cache.observe(decision)
    route = planner.plan(current)
    assert route.status == ReturnStatus.COMPLETE
    validator = RouteValidator()

    # Two collinear metre-long segments in reverse order. At x=1.85 the
    # obstacle is farther than the inflated margin from segment 1.
    obstacle = (1.85, .1, 0.)
    hazard_center = (.15, .1, 0.)
    far = synthetic_scan(current, (2., 4., 0.))
    near = synthetic_scan(current, obstacle)
    stale = synthetic_scan(past, obstacle)
    wrong_pose = replace(near, pose=replace(near.pose, coordinate_frame="lidar_segment_7", segment=7))
    zone = HazardZone("controlled_hazard", now, "lidar_segment_0", "lidar_origin", 0,
                      hazard_center, .09, .02, "high", "controlled synthetic source", True)
    coverage = tuple(SpatialCoverage(
        kind, kind, now, "lidar_segment_0", "lidar_origin", 0, (1., 0., 0.), 4., 0.,
        far.evidence_id if kind == "obstacle" else "controlled_hazard_sensor",
        "controlled synthetic volume observed in full", True, True,
    ) for kind in ("obstacle", "hazard"))
    clear, blocked, hazardous, unknown = "provisionally_clear", "blocked", "hazardous", "unknown"
    cases = (
        ("clear", (far,), (), coverage, (clear, clear), (clear, clear), None, None),
        ("introduced_obstacle", (near,), (), coverage, (blocked, clear), (blocked, clear), obstacle, None),
        ("hazard_zone", (far,), (zone,), coverage, (clear, hazardous), (clear, hazardous), None, hazard_center),
        ("stale_evidence", (stale,), (), tuple(replace(c, timestamp_ns=past.state.timestamp_ns)
                                               for c in coverage), (blocked, clear), (unknown, unknown), obstacle, None),
        ("incompatible_localization", (wrong_pose,), (), coverage, (blocked, clear),
         (unknown, unknown), obstacle, None),
        ("conflicting_ids_far_first", (far, near), (), coverage, (blocked, clear),
         (blocked, unknown), obstacle, None),
        ("conflicting_ids_near_first", (near, far), (), coverage, (blocked, clear),
         (blocked, unknown), obstacle, None),
        ("missing_coverage", (far,), (), (), (clear, clear), (unknown, unknown), None, None),
        ("missing_scan", (), (), coverage, (blocked, clear), (unknown, unknown), obstacle, None),
    )
    results = {}
    for name, scans, zones, regions, truth, expected, obstacle_point, hazard_point in cases:
        started = perf_counter_ns()
        validation = validator.validate(route, current, now, lidar_observations=scans,
                                        hazard_zones=zones, coverage=regions)
        ms = elapsed_ms(started)
        actual = tuple(s.status.value for s in validation.segments)
        if actual != expected:
            raise AssertionError(f"{name}: expected {expected}, got {actual}")
        results[name] = {
            "truth": truth, "obstacle_m": obstacle_point, "hazard_center_m": hazard_point,
            "false_clearances": sum(a == clear and t != clear for a, t in zip(actual, truth)),
            "unsafe_segments_in_unvalidated_candidate": sum(t != clear for t in truth),
            "latency_ms": ms, "validation": validation.to_dict(),
        }
    assert results["conflicting_ids_far_first"]["validation"] == results["conflicting_ids_near_first"]["validation"]
    return {
        "naive": naive_route(cache, current), "continuity_aware": route.to_dict(),
        "cases": results, "segments": dict(Counter(
            s["status"] for case in results.values() for s in case["validation"]["segments"])),
        "false_clearances": sum(case["false_clearances"] for case in results.values()),
        "unsafe_segments_in_unvalidated_candidate": sum(
            case["unsafe_segments_in_unvalidated_candidate"] for case in results.values()),
        "latency_ms": distribution([case["latency_ms"] for case in results.values()]),
    }


def plot_recorded(results, plt, output):
    # Keep each native frame in its own panel and draw only actual cache links.
    panels = []
    for mission, scenarios in results.items():
        for scenario in ("clean", "simultaneous_loss"):
            run = scenarios[scenario]
            groups = {}
            for point in run["cache"]["waypoints"]:
                identity = (point["coordinate_frame"], point["position_origin"], point["segment"])
                groups.setdefault(identity, []).append(point)
            for (frame, origin, segment), points in groups.items():
                title = f"{'Original' if MISSIONS[mission] else 'Extended'} · {scenario.replace('_', ' ')}"
                panels.append((title, f"LiDAR segment {segment}" if segment is not None else "Simulated GPS frame",
                               points))
    fig, axes = plt.subplots(math.ceil(len(panels) / 3), 3, squeeze=False, figsize=(12, 3.6 * math.ceil(len(panels) / 3)))
    for ax, (title, frame, points) in zip(axes.flat, panels):
        by_id = {p["waypoint_id"]: p for p in points}
        for point in points:
            previous = by_id.get(point["previous_waypoint_id"])
            if previous is not None:
                edge = np.array([previous["position_m"], point["position_m"]])
                ax.plot(edge[:, 0], edge[:, 1], color="#2962a3", linewidth=1.4)
        xy = np.array([p["position_m"][:2] for p in points])
        ax.scatter(*xy.T, s=16, color="#2962a3", zorder=3)
        starts = np.array([p["position_m"][:2] for p in points if p["path_start"]])
        if len(starts):
            ax.scatter(*starts.T, s=42, color="#a64b13", marker="s", zorder=4)
        ax.set(title=f"{title}\n{frame}  ({len(points)} waypoints)", xlabel="x (m)", ylabel="y (m)")
        ax.set_aspect("equal", adjustable="datalim")
        ax.grid(alpha=.2)
    for ax in list(axes.flat)[len(panels):]:
        ax.axis("off")
    fig.suptitle("Recorded cached trajectories · native frames · squares mark path starts")
    fig.tight_layout()
    fig.savefig(output / "return_routes_recorded.png", dpi=150)
    plt.close(fig)


def plot_synthetic(result, plt, output):
    from matplotlib.lines import Line2D
    from matplotlib.patches import Circle

    colors = {"blocked": "#b33131", "hazardous": "#b66a09",
              "provisionally_clear": "#127c5b", "unknown": "#697382"}
    fig, axes = plt.subplots(3, 3, figsize=(11, 6.5))
    for ax, (name, case) in zip(axes.flat, result["cases"].items()):
        for seg in case["validation"]["segments"]:
            ax.plot([seg["start_m"][0], seg["end_m"][0]], [0, 0], lw=5, color=colors[seg["status"]])
        ax.scatter([0, 1, 2], [0, 0, 0], s=18, color="black", zorder=4)
        if case["obstacle_m"] is not None:
            ax.scatter(*case["obstacle_m"][:2], marker="x", color="black", zorder=5)
        if case["hazard_center_m"] is not None:
            ax.add_patch(Circle(case["hazard_center_m"][:2], .09, color="#b66a09", alpha=.35))
        ax.set(title=name.replace("_", " "), xlim=(-.12, 2.12), ylim=(-.25, .38), xticks=(0, 1, 2))
        ax.set_yticks([])
    handles = [Line2D([0], [0], color=color, lw=4, label=status.replace("_", " "))
               for status, color in colors.items()]
    fig.legend(handles=handles, loc="lower center", ncol=4)
    fig.suptitle("Synthetic return from x=2 m to x=0 m · × obstacle · shaded hazard")
    fig.tight_layout(rect=(0, .06, 1, 1))
    fig.savefig(output / "return_routes_synthetic.png", dpi=150)
    plt.close(fig)


def main():
    output = ROOT / "outputs"
    output.mkdir(exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR", str(output / "matplotlib"))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    controlled = synthetic()
    replays = {}
    for mission, gps_configured in MISSIONS.items():
        replays[mission] = {}
        for scenario in SCENARIOS:
            print(f"Evaluating {mission} / {scenario}", flush=True)
            run = recorded(mission, scenario, gps_configured)
            statuses = run["summary"]["evidence_aware"]
            if statuses["segments"].get("provisionally_clear", 0):
                raise AssertionError("Recorded replay lacks spatial coverage")
            replays[mission][scenario] = run
    result = {
        "schema_version": 1, "failure_interval_ns": [START, END],
        "recorded_spatial_coverage": "unavailable",
        "recorded": replays, "synthetic": controlled,
    }
    (ROOT / "docs" / "RETURN_ROUTE_COMPARISON_RESULTS.json").write_text(
        json.dumps(result, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
    plot_recorded(replays, plt, output)
    plot_synthetic(controlled, plt, output)


if __name__ == "__main__":
    main()

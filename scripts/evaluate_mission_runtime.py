"""Full Step 36D replays. Run one mission per process for isolated peak memory."""

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import sys
from time import monotonic_ns, perf_counter_ns
from unittest.mock import patch

os.environ.setdefault("OMP_NUM_THREADS", "1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.evaluate_acoustic_perception import process_memory
from scripts.evaluate_mission_navigation import latency
from src.fusion import MissingSensorPipeline
from src.navigation import NavigationFailureInterval, NavigationFailureMode, NavigationHealthPipeline
from src.rescue.mission_navigation import MissionNavigation
from src.runtime import PlaybackController, browser_payload, create_recorded_fire_runtime, create_recorded_navigation_runtime


NS = 1_000_000_000
FIRE = "fire_scene_01"
ORIGINAL = "newer_college_01"
EXTENDED = "newer_college_extended_12_23"
EXPECTED = {FIRE: 5564, ORIGINAL: 100, EXTENDED: 109}


def interval(sensor, start, end):
    return NavigationFailureInterval(sensor, NavigationFailureMode.UNAVAILABLE, round(start * NS), round(end * NS))


def controls(playback):
    before = playback.start()["runtime"]
    first = playback.poll()["runtime"]
    assert playback.poll()["wait_ns"] > 0
    assert playback.status()["runtime"] == first
    assert playback.assess(force=True) is None
    try:
        playback.request_return()
    except RuntimeError:
        pass
    else:
        raise AssertionError("Staged observation accepted return control")
    playback.pause()
    playback.set_speed(4)
    assert playback.resume()["wait_ns"] > 0
    playback.pause()
    stepped = playback.step()["runtime"]
    assert stepped["state"] == "paused" and stepped["processed_ticks"] == 2
    assert stepped["last_timestamp_ns"] > first["last_timestamp_ns"]
    old = playback.assess(force=True)["data"]
    playback.resume()
    assert playback.poll()["wait_ns"] > 0
    stopped = playback.stop()["runtime"]
    assert stopped["processed_ticks"] == 2 and stopped["current"] is None and not stopped["cleanup_uncertain"]
    fresh = playback.restart()["runtime"]
    assert fresh["mission"] != before["mission"] and fresh["processed_ticks"] == 0
    tick = playback.poll()["runtime"]
    assert tick["last_timestamp_ns"] == first["last_timestamp_ns"] and tick["current"]["navigation"] == first["current"]["navigation"]
    with patch.object(MissionNavigation, "assess", return_value=old):
        assert playback.assess(force=True) is None
    assert playback.status()["runtime"]["state"] == "failed"
    return ["pending_hidden", "pending_assessment_and_return_blocked", "pause_resume", "staged_step",
            "speed_change", "stop_discards_pending", "restart_clock_and_state", "foreign_stale_report_rejected"]


def fire_key(seconds, frames):
    return seconds, tuple(sorted((name, item) for name, item in frames.items() if item is not None))


def run(name):
    fire = name == FIRE
    virtual = not fire

    def clock():
        return 0 if virtual else monotonic_ns()

    if fire:
        runtime = create_recorded_fire_runtime()
    else:
        intervals = [interval(sensor, 2, 2.5) for sensor in ("gps", "lidar", "imu")]
        intervals.append(interval("lidar", 3, 3.3))
        if name == ORIGINAL:
            intervals.append(interval("gps", 1, 1.4))
        runtime = create_recorded_navigation_runtime(ROOT / "config/missions" / f"{name}.json",
                                                     failure_intervals=intervals)
    playback = PlaybackController(runtime, speed=None if fire else .5, clock=clock)
    read_counts = Counter()
    emitted = Counter()
    input_digest, output_digest = hashlib.sha256(), hashlib.sha256()
    source_type = MissingSensorPipeline if fire else NavigationHealthPipeline
    original_read = source_type.read

    def digest(target, key):
        target.update(json.dumps(key, separators=(",", ":")).encode() + b"\n")

    def observed_read(source):
        item = original_read(source)
        if item is not None:
            if fire:
                obs = item.fused.perception
                if obs.timestamp_seconds < 0:
                    read_counts["pre_roll"] += 1
                    return item
                frames = {k: (v.sensor_id, v.frame_index, v.timestamp_seconds, v.content_revision) if v else None
                          for k, v in obs.mission.environment.video.frames.items()}
                key = fire_key(obs.timestamp_seconds, frames)
            else:
                obs = item.observation
                key = obs.timestamp_ns, obs.relative_timestamp_ns
            read_counts["eligible"] += 1
            digest(input_digest, key)
        return item

    poll_ms, assess_ms, tick_bytes, report_bytes = [], [], [], []
    modes, gps, routes, coverage, limits = Counter(), Counter(), Counter(), Counter(), Counter()
    memory = []
    controls_passed = []
    try:
        if not fire:
            controls_passed = controls(playback)
            virtual = False
            playback.set_speed(None)
        start = perf_counter_ns()
        with patch.object(source_type, "read", observed_read):
            opened = playback.restart() if not fire else playback.start()
            assert opened["runtime"]["state"] == "running", opened
            startup_ms = (perf_counter_ns() - start) / 1e6
            mission = opened["runtime"]["mission"]
            processing_started = perf_counter_ns()
            previous = None
            while True:
                index = len(poll_ms)
                if name == EXTENDED and index == 6:
                    playback.request_return()
                if not fire and index == 50:
                    playback.cancel_return()
                started = perf_counter_ns()
                status = playback.poll()
                duration = (perf_counter_ns() - started) / 1e6
                tick = status["runtime"]
                if tick["state"] != "running":
                    assert tick["state"] == "completed", tick["errors"]
                    assert tick["current"] is None and not tick["cleanup_uncertain"]
                    assert playback.assess(force=True) is None
                    break
                poll_ms.append(duration)
                now = tick["last_timestamp_ns"]
                assert previous is None or now > previous
                previous = now
                data = tick["current"]
                if fire:
                    for row in data["observations"]:
                        frames = {k: (v["sensor_id"], v["frame_index"], v["source_timestamp_seconds"], v["content_revision"])
                                  if v else None for k, v in row["frames"].items()}
                        assert round(row["decision_timestamp_seconds"] * NS) == now
                        digest(output_digest, fire_key(row["decision_timestamp_seconds"], frames))
                        emitted["eligible"] += 1
                        assert all(e["location"] is None for e in row["rescue_events"])
                        for component in row["perception"].values():
                            if component["status"] == "error":
                                emitted["perception_component_errors"] += 1
                else:
                    digest(output_digest, (now, data["relative_timestamp_ns"]))
                    emitted["eligible"] += 1
                    state = data["navigation"]["state"]
                    modes[data["navigation"]["mode"]] += 1
                    gps[data["gps_status"]] += 1
                    active = dict(data["failure_injection"]["active"])
                    if set(active) == {"gps", "lidar", "imu"}:
                        assert state["position_m"] is None and state["orientation"] is None
                        emitted["total_failure_abstentions"] += 1
                    if data["return_requested"]:
                        emitted["return_requested"] += 1
                    if index >= 50:
                        assert not data["return_requested"]
                wire = browser_payload(status)
                assert int(wire["runtime"]["last_timestamp_ns"]) == now
                tick_bytes.append(len(json.dumps(wire, separators=(",", ":"), allow_nan=False).encode()))
                if status["assessment_due"]:
                    started = perf_counter_ns()
                    report = playback.assess()
                    assess_ms.append((perf_counter_ns() - started) / 1e6)
                    assert report and report["mission"] == mission and report["timestamp_ns"] == now
                    assert playback.assess() is None
                    payload = report["data"]
                    snapshot = payload["rescue_snapshot"]
                    limits["incident_tracks"] = max(limits["incident_tracks"], len(snapshot["incidents"]))
                    assert len(snapshot["incidents"]) <= 256 and not snapshot["spatial_layers"]
                    assert all(len(track["observations"]) <= 16 for track in snapshot["incidents"])
                    encoded = json.dumps(browser_payload(report), separators=(",", ":"), allow_nan=False)
                    report_bytes.append(len(encoded.encode()))
                    if not fire:
                        assert '"xyz"' not in encoded and not payload["preferred_candidate"]
                        route = payload["original_route"]
                        routes[route["status"] if route else "not_requested"] += 1
                        impact = payload["original_impact"]
                        if not data["return_requested"]:
                            assert route is None and impact is None
                        if impact:
                            coverage[impact["status"]] += 1
                            assert impact["status"] != "provisionally_clear"
                        ray = payload["ray_space"]
                        if ray:
                            assert not ray["confirmed_obstacle_coverage"] and not ray["confirmed_hazard_coverage"]
                            limits["display_cells_per_kind"] = max(limits["display_cells_per_kind"],
                                len(ray["hit_cells"]), len(ray["ray_supported_cells"]))
                            assert limits["display_cells_per_kind"] <= 512
                        limits["trajectory_waypoints"] = max(limits["trajectory_waypoints"],
                                                             len(payload["trajectory"]["waypoints"]))
                if index % 500 == 0:
                    memory.append({"tick": index + 1, **(process_memory() or {})})
                    if fire:
                        print(f"{name}: {index + 1} ticks", flush=True)
            wall_seconds = (perf_counter_ns() - processing_started) / NS
        assert input_digest.digest() == output_digest.digest()
        assert emitted["eligible"] == read_counts["eligible"] == EXPECTED[name]
        assert len(poll_ms) == EXPECTED[name]
        memory.append({"tick": len(poll_ms), **(process_memory() or {})})
        return dict(mission=name, requested_speed="unpaced", controls=controls_passed,
                    source_counts=read_counts, published_counts=emitted, ticks=len(poll_ms),
                    observation_sha256=output_digest.hexdigest(), terminal_state=tick["state"],
                    achieved_speed=status["achieved_speed"], startup_ms=startup_ms, processing_wall_seconds=wall_seconds,
                    total_poll_seconds=sum(poll_ms)/1000, poll_latency=latency(poll_ms), assessments=len(assess_ms),
                    total_assessment_seconds=sum(assess_ms)/1000, assessment_latency=latency(assess_ms),
                    browser_tick_bytes=[min(tick_bytes), max(tick_bytes)], browser_report_bytes=[min(report_bytes), max(report_bytes)],
                    memory_samples=memory, sampled_bounds=limits, modes=modes, gps=gps, routes=routes, validation=coverage)
    finally:
        playback.stop()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mission", choices=EXPECTED)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = run(args.mission)
    data = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if args.output is not None:
        args.output.write_text(data, encoding="utf-8")
    print(data)


if __name__ == "__main__":
    main()

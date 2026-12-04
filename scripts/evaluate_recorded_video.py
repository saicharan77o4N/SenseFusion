"""Compare loopback video delivery and profile two warmed recorded fire runs."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import argparse
from http.client import HTTPConnection
import json
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Event, Thread
from time import perf_counter
from unittest.mock import patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dashboard import cameras, service
from dashboard.server import DashboardHTTPServer
from src.acquisition.mission_config import load_config
from src.perception.fire_detector import FireDetector
from src.rescue import RescueTracker
from src.runtime import MissionRuntime, PlaybackController, RecordedFireSource


def summary(values):
    return {"n": len(values), "median": round(float(np.median(values)), 3),
            "p95": round(float(np.percentile(values, 95)), 3)}


def media_info():
    paths = load_config(service.FIRE_CONFIG)["resolved_paths"]
    result = {}
    for name in ("rgb", "thermal"):
        with_file = cv2.VideoCapture(str(paths[name]))
        try:
            fps = with_file.get(cv2.CAP_PROP_FPS)
            frames = with_file.get(cv2.CAP_PROP_FRAME_COUNT)
            if fps <= 0 or frames <= 0:
                raise ValueError(f"Missing source timing for {name}")
            result[name] = {"fps": fps, "frames": int(frames),
                            "bytes_per_second": paths[name].stat().st_size / (frames / fps)}
        finally:
            with_file.release()
    return result


def gpu_samples(stop, output):
    utility = shutil.which("nvidia-smi")
    if not utility:
        return
    while not stop.is_set():
        try:
            query = subprocess.check_output([utility, "--query-gpu=utilization.gpu",
                                            "--format=csv,noheader,nounits"], text=True, timeout=3)
            output.append(int(query.splitlines()[0]))
        except (subprocess.SubprocessError, OSError, ValueError, IndexError):
            return
        stop.wait(.5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ticks", type=int, default=60)
    ticks = parser.parse_args().ticks
    if ticks < 2:
        parser.error("at least two ticks required")
    sources = media_info()
    server = DashboardHTTPServer(0)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    origin = f"http://{server.authority}"
    samples = defaultdict(list)

    def request(path, *, command=None, jpeg=False, headers=None):
        headers = dict(headers or {})
        if command:
            headers.update({"Origin": origin, "Content-Type": "application/json", "X-SenseFusion-Command": "1"})
        if jpeg:
            headers["X-SenseFusion-Cameras"] = "1"
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=90)
        try:
            conn.request("POST" if command else "GET", path, json.dumps(command) if command else None, headers)
            response = conn.getresponse()
            data = response.read()
            if response.status not in (200, 206):
                raise RuntimeError(f"{path}: {response.status} {data[:160]}")
            return data
        finally:
            conn.close()

    def control(action, jpeg=False, **fields):
        data = json.loads(request("/api/command", command={"action": action, **fields}, jpeg=jpeg))
        if data["playback"]["runtime"]["state"] == "failed":
            raise RuntimeError(data["playback"]["runtime"]["errors"])
        return data

    def instrument(stack, owner, attribute, label, *, static=False, accepted=lambda _value: True):
        original = getattr(owner, attribute)
        def measure(*args, **kwargs):
            started = perf_counter()
            value = original(*args, **kwargs)
            if accepted(value):
                samples[label].append((perf_counter() - started) * 1000)
            return value
        stack.enter_context(patch.object(owner, attribute, staticmethod(measure) if static else measure))

    def transfer(path, headers=None):
        started = perf_counter()
        data = request(path, headers=headers)
        return len(data), (perf_counter() - started) * 1000

    def run(jpeg, pool):
        control("start", jpeg, mission="fire")
        control("set_speed", jpeg, speed=None)
        samples.clear()
        stop = Event()
        gpu = []
        sampler = Thread(target=gpu_samples, args=(stop, gpu))
        sampler.start()
        media = []
        seen = {}
        paired_errors = []
        wall = perf_counter()
        if not jpeg:
            # A bounded byte workload sized for the same nominal span; not a browser trace.
            for name, info in sources.items():
                end = round(info["bytes_per_second"] * (ticks - 1) / sources["rgb"]["fps"]) - 1
                media.append(pool.submit(transfer, f"/api/recording/fire/{name}", {"Range": f"bytes=0-{end}"}))
        try:
            for _ in range(ticks):
                started = perf_counter()
                reply = control("poll", jpeg)
                samples["poll"].append((perf_counter() - started) * 1000)
                playback = reply["playback"]
                runtime = playback["runtime"]
                offset = runtime["recording_alignment"]["thermal_offset_seconds"]
                for observation in runtime["current"]["observations"]:
                    frames = observation["frames"]
                    rgb, thermal = frames.get("rgb"), frames.get("thermal")
                    if rgb is not None and thermal is not None:
                        paired_errors.append(abs(rgb["source_timestamp_seconds"] -
                                                 thermal["source_timestamp_seconds"] - offset) * 1000)
                if playback["assessment_due"]:
                    started = perf_counter()
                    control("assess", jpeg)
                    samples["assessment"].append((perf_counter() - started) * 1000)
                if jpeg:
                    for name, feed in reply["cameras"]["feeds"].items():
                        token = (feed["frame"] or {}).get("token")
                        if token and seen.get(name) != token:
                            seen[name] = token
                            media.append(pool.submit(transfer, f"/api/camera/{name}?frame={token}"))
                    # Emulate a client that finishes outstanding images before the next poll.
                    for job in media[-2:]:
                        job.result()
            transfers = [job.result() for job in media]
            elapsed = perf_counter() - wall
        finally:
            stop.set()
            sampler.join()
        control("stop", jpeg)
        runtime = playback["runtime"]
        span = int(runtime["elapsed_ns"]) / 1e9
        return {"mode": "jpeg" if jpeg else "native", "ticks": runtime["processed_ticks"],
                "mission_seconds": span, "wall_seconds": round(elapsed, 3),
                "throughput_x": round(span / elapsed, 3), "alignment": runtime["recording_alignment"],
                "media_bytes": sum(size for size, _ in transfers),
                "media_ms": summary([ms for _, ms in transfers]),
                "paired_frame_offset_error_ms": summary(paired_errors) if paired_errors else None,
                "gpu_percent_device_wide": gpu, "stage_ms": {key: summary(value) for key, value in samples.items()}}

    try:
        with ExitStack() as stack, ThreadPoolExecutor(max_workers=2) as pool:
            instrument(stack, FireDetector, "infer", "firewatch_cpu", accepted=lambda result: result.status == "success")
            instrument(stack, RecordedFireSource, "advance", "fire_pipeline")
            instrument(stack, MissionRuntime, "_detached", "runtime_json", static=True)
            instrument(stack, service, "exact_json", "http_projection")
            instrument(stack, PlaybackController, "_status", "playback_snapshot")
            instrument(stack, RescueTracker, "snapshot", "rescue_snapshot")
            instrument(stack, cameras, "encode_jpeg", "jpeg_encode")
            control("start", mission="fire")
            control("set_speed", speed=None)
            for _ in range(6):
                control("poll")
            control("assess")
            control("stop")
            print(json.dumps({"sources": sources, "runs": [run(False, pool), run(True, pool)]}, indent=2))
    finally:
        server.shutdown()
        worker.join()
        server.mission_call(server.service.close)
        server.server_close()


if __name__ == "__main__":
    main()

"""Full recorded fire replay through the loopback API, with stage timings."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import asdict
from functools import partial, wraps
from http.client import HTTPConnection
import json
from pathlib import Path
import sys
from threading import Event, Thread
from time import perf_counter, sleep
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dashboard import service
from dashboard.server import DashboardHTTPServer, Handler
from scripts.evaluate_acoustic_perception import process_memory
from src.acquisition.mission_config import load_config
from src.acquisition.mission_pipeline import MissionPipeline
from src.acquisition.replay_engine import ReplayEngine
from src.acquisition.video_sensor import VideoSensor
from src.fusion import FusionPipeline, MissingSensorPipeline
from src.perception.ast_audio_detector import ASTAudioDetector
from src.perception.audio_detector import AudioDetector
from src.perception.fire_detector import FireDetector
from src.perception.perception_pipeline import PerceptionPipeline
from src.perception.rgb_detector import RGBDetector
from src.perception.thermal_detector import ThermalDetector
from src.rescue import RescueTracker
from src.runtime import MissionRuntime, PlaybackController, RecordedFireSource
from src.sensor_health import RecoveryPipeline, SensorHealthMonitor
import src.sensor_health.monitor as health


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("label")
    parser.add_argument("--overlay", type=Path)
    parser.add_argument("--paced", action="store_true")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--compact", action="store_true")
    parser.add_argument("--no-batch", action="store_true", help="Reproduce compact polling before batching")
    parser.add_argument("--opencv-threads", type=int)
    args = parser.parse_args()
    backend = "opencv_cpu"
    if args.overlay:
        from scripts.run_firewatch_candidate import activate
        activate(args.overlay)
        backend = "ort_cuda"
    import cv2
    if args.opencv_threads:
        cv2.setNumThreads(args.opencv_threads)
    out = ROOT / "outputs/firewatch-throughput"
    out.mkdir(parents=True, exist_ok=True)
    factory = partial(service.open_player, firewatch_backend=backend, optimized_playback=args.compact)
    server = DashboardHTTPServer(0, service.DashboardService(factory, batch_polling=not args.no_batch))
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    samples = defaultdict(list)
    hardware = []
    stop = Event()
    placements = Counter()
    fire_frames = []
    profile_pending = False

    def request(path, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=90)
        try:
            headers = dict(headers or {})
            if body:
                headers.update({"Origin": "http://" + server.authority,
                                "Content-Type": "application/json", "X-SenseFusion-Command": "1"})
                if args.compact:
                    headers["X-SenseFusion-Telemetry"] = "compact"
            conn.request("POST" if body else "GET", path, json.dumps(body) if body else None, headers)
            response = conn.getresponse()
            data = response.read()
            if response.status not in (200, 206):
                raise RuntimeError((response.status, data[:200]))
            return data
        finally:
            conn.close()

    def command(action, **values):
        data = request("/api/command", {"action": action, **values})
        samples["response_bytes"].append(len(data))
        result = json.loads(data)["playback"]
        if result["runtime"]["state"] == "failed":
            raise RuntimeError(result["runtime"]["errors"])
        return result

    def sample_hardware():
        import pynvml as nv
        import psutil
        nv.nvmlInit()
        try:
            gpu = nv.nvmlDeviceGetHandleByIndex(0)
            process = psutil.Process()
            while not stop.is_set():
                hardware.append({"gpu": nv.nvmlDeviceGetUtilizationRates(gpu).gpu,
                                 "vram": nv.nvmlDeviceGetMemoryInfo(gpu).used,
                                 "cpu": process.cpu_percent(),
                                 "threads": process.num_threads(),
                                 "context_switches": sum(process.num_ctx_switches())})
                stop.wait(.5)
        finally:
            nv.nvmlShutdown()

    def instrument(stack, owner, method, label, *, static=False, only_success=False):
        original = getattr(owner, method)
        @wraps(original)
        def measure(*pos, **kw):
            start = perf_counter()
            result = original(*pos, **kw)
            if not only_success or getattr(result, "status", None) == "success":
                samples[label].append((perf_counter()-start)*1000)
                if label == "fire":
                    frame = pos[1]
                    fire_frames.append({"frame": frame.frame_index, "timestamp_seconds": frame.timestamp_seconds,
                                        "detections": [asdict(d) for d in result.detections]})
            return result
        stack.enter_context(patch.object(owner, method, staticmethod(measure) if static else measure))

    def native_ranges(name, size):
        read = 0
        while read < size and not stop.is_set():
            data = request(f"/api/recording/fire/{name}", headers={"Range": f"bytes={read}-{min(read+4194303,size-1)}"})
            read += len(data)
            if stop.wait(.55):
                break
        return read

    original_open, original_forward = FireDetector._open_ort, FireDetector.forward

    def profile_open(detector, model, prefix):
        return original_open(detector, model, out / args.label if profile_pending else prefix)

    def profile_forward(detector, *pos, **kw):
        nonlocal profile_pending
        output = original_forward(detector, *pos, **kw)
        if profile_pending:
            for entry in json.loads(Path(detector.session.end_profiling()).read_text(encoding="utf-8")):
                provider = entry.get("args", {}).get("provider")
                if entry.get("cat") == "Node" and provider:
                    placements[provider] += 1
            profile_pending = False
        return output

    try:
        with ExitStack() as stack, ThreadPoolExecutor(max_workers=2) as pool:
            for owner, method, label in (
                (VideoSensor,"read","video_decode"), (ReplayEngine,"read","sync_and_video"),
                (MissionPipeline,"read","acquisition_inclusive"),
                (SensorHealthMonitor,"assess_mission","sensor_health"), (SensorHealthMonitor,"_frozen","hash_and_freeze"),
                (RecoveryPipeline,"read","recovery_inclusive"), (PerceptionPipeline,"read","perception_inclusive"),
                (FusionPipeline,"read","fusion_inclusive"), (MissingSensorPipeline,"read","reconstruction_inclusive"),
                (RescueTracker,"update","tracking"), (RescueTracker,"snapshot","rescue_snapshot"),
                (RecordedFireSource,"advance","source_advance"), (PlaybackController,"_status","snapshot"),
                (service,"exact_json","browser_projection"), (Handler,"_json","http_json_and_write"),
            ):
                instrument(stack, owner, method, label)
            instrument(stack, MissionRuntime, "_detached", "runtime_json", static=True)
            for owner, method, label in ((FireDetector,"infer","fire"), (RGBDetector,"infer","person"),
                (ThermalDetector,"process","thermal"), (AudioDetector,"process","yamnet"),
                (ASTAudioDetector,"process","ast")):
                instrument(stack, owner, method, label, only_success=True)
            stack.enter_context(patch.object(FireDetector,"_open_ort",profile_open))
            stack.enter_context(patch.object(FireDetector,"forward",profile_forward))
            command("start",mission="fire")
            command("set_speed",speed=None)
            for _ in range(45):
                command("poll")
            command("assess",force=True)
            command("stop")
            profile_pending = bool(args.overlay)
            command("start",mission="fire")
            command("set_speed",speed=1 if args.paced else None)
            samples.clear()
            fire_frames.clear()
            sampler = Thread(target=sample_hardware)
            sampler.start()
            paths = load_config(service.FIRE_CONFIG)["resolved_paths"]
            streams = [pool.submit(native_ranges, name, paths[name].stat().st_size) for name in ("rgb","thermal")]
            began = perf_counter()
            first = None
            clock_id = None
            last = None
            try:
                while True:
                    tick = perf_counter()
                    result = command("poll")
                    samples["poll_rtt"].append((perf_counter()-tick)*1000)
                    runtime = result["runtime"]
                    if runtime["state"] == "completed":
                        # EOF can share a compact response with the last releases.
                        last = int(runtime["last_timestamp_ns"])
                        break
                    assert runtime["state"] == "running"
                    timestamp = int(runtime["last_timestamp_ns"])
                    if first is None:
                        first = timestamp
                        first_wall = perf_counter()
                        clock_id = runtime["mission"]["clock_id"]
                    assert clock_id == runtime["mission"]["clock_id"]
                    if timestamp != last and args.paced:
                        samples["evidence_lag"].append(max(0., (perf_counter()-first_wall)*1000-(timestamp-first)/1e6))
                    last = timestamp
                    if result["assessment_due"]:
                        tick = perf_counter()
                        command("assess")
                        samples["assessment_rtt"].append((perf_counter()-tick)*1000)
                    if args.limit and runtime["processed_ticks"] >= args.limit:
                        break
                    if not args.compact:
                        tick = perf_counter()
                        sleep(max(.005, int(result["wait_ns"])/1e9) if args.paced else .005)
                        samples["poll_wait"].append((perf_counter()-tick)*1000)
                    elif args.paced and int(result["wait_ns"]):
                        tick = perf_counter()
                        sleep(max(.005, ((int(result["wait_ns"]) + 999_999)//1_000_000)/1000))
                        samples["poll_wait"].append((perf_counter()-tick)*1000)
                wall = perf_counter()-began
            finally:
                stop.set()
                sampler.join()
            assert not args.overlay or placements["CUDAExecutionProvider"]
            result = {"label": args.label, "backend": backend, "paced": args.paced,
                      "opencv_threads": cv2.getNumThreads(), "ticks":runtime["processed_ticks"],
                      "duration_s":(last-first)/1e9, "wall_s":wall, "throughput_x":(last-first)/1e9/wall,
                      "native_bytes":[job.result() for job in streams], "placement":dict(placements),
                      "fire_frames":fire_frames,
                      "peak_ram":process_memory(), "hardware":hardware,
                      "stages":{key:{"count":len(v), "sum":sum(v), "p50":float(np.median(v)), "p95":float(np.percentile(v,95))}
                                for key,v in samples.items() if v}}
            (out / f"{args.label}.json").write_text(json.dumps(result,indent=2), encoding="utf-8")
            print({k:result[k] for k in ("label","ticks","wall_s","throughput_x","placement")},flush=True)
    finally:
        server.shutdown()
        worker.join()
        server.mission_call(server.service.close)
        server.server_close()


if __name__ == "__main__":
    main()

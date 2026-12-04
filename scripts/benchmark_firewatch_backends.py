"""Reproduce the isolated FireWatch A/B/C benchmark on the local recording."""

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.evaluate_acoustic_perception import process_memory
from src.perception.fire_detector import FIREWATCH_BACKENDS, FireDetector

RESULTS = ROOT / "outputs/firewatch-ort132/benchmark"
RUNS, WARMUP, COUNT = 3, 30, 75


def digest(array):
    return hashlib.sha256(memoryview(array).cast("B")).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False), encoding="utf-8")


def prepare_corpus(path):
    from src.acquisition.mission_config import load_config
    recording = load_config(ROOT / "config/missions/fire_scene_01.json")["resolved_paths"]["rgb"]
    reader = cv2.VideoCapture(str(recording))
    try:
        frames = int(reader.get(cv2.CAP_PROP_FRAME_COUNT))
        indices = np.linspace(0, frames - 1, COUNT, dtype=int).tolist()
        if len(set(indices)) != COUNT:
            raise RuntimeError("Not enough frames for the benchmark corpus")
        metadata = []
        for index in indices:
            if not reader.set(cv2.CAP_PROP_POS_FRAMES, index):
                raise RuntimeError(f"Could not seek frame {index}")
            ok, frame = reader.read()
            if not ok:
                raise RuntimeError(f"Could not decode frame {index}")
            np.save(path / f"{index}.npy", frame, allow_pickle=False)
            metadata.append({"frame": index, "source": "recording", "image_sha256": digest(frame)})
    finally:
        reader.release()
    fire_images = ROOT / "data/flame3/sycan_24/Fire/rgb_corrected"
    for image in sorted(fire_images.glob("*")):
        if image.suffix.lower() not in (".jpeg", ".jpg", ".png"):
            continue
        frame = cv2.imread(str(image))
        if frame is None:
            raise RuntimeError(f"Could not decode {image}")
        label = f"flame3-fire-{image.stem}"
        np.save(path / f"{label}.npy", frame, allow_pickle=False)
        metadata.append({"frame": label, "source": str(image.relative_to(ROOT)), "image_sha256": digest(frame)})
    save(path / "corpus.json", {"recording": str(recording.relative_to(ROOT)), "frames": metadata})


def summary(values):
    return {**dict(zip(("p50", "p95", "p99"), map(float, np.percentile(values, (50, 95, 99))))),
            "max": float(max(values))}


@contextmanager
def gpu_monitor():
    import pynvml as nv

    nv.nvmlInit()
    stop = Event()
    samples = []
    handle = nv.nvmlDeviceGetHandleByIndex(0)

    def sample():
        while not stop.is_set():
            samples.append(nv.nvmlDeviceGetMemoryInfo(handle).used)
            stop.wait(.025)

    worker = Thread(target=sample)
    worker.start()
    try:
        yield samples
    finally:
        stop.set()
        worker.join()
        nv.nvmlShutdown()


def prove_placement(path, blob):
    detector = FireDetector(backend="ort_cuda", profile_prefix=path / "cuda-nodes")
    detector.forward(blob)
    filename = Path(detector.session.end_profiling())
    placement = Counter()
    for entry in json.loads(filename.read_text(encoding="utf-8")):
        args = entry.get("args", {})
        if entry.get("cat") == "Node" and args.get("provider"):
            placement[(args["provider"], args["op_name"])] += 1
    options = detector.session.get_provider_options()["CUDAExecutionProvider"]
    if options["use_tf32"] != "0" or not any(
        provider == "CUDAExecutionProvider" and "conv" in op.lower() for provider, op in placement
    ):
        raise RuntimeError(f"CUDA placement or FP32 verification failed: {placement}, {options}")
    return {"providers": detector.session.get_providers(), "use_tf32": options["use_tf32"],
            "nodes": [{"provider": provider, "op": op, "count": count}
                      for (provider, op), count in sorted(placement.items())],
            "profile": filename.name, "ort_origin": detector._ort.__file__}


def timed_run(detector, path, corpus, raw):
    batch = defaultdict(list)
    prep_hashes = []
    detections = []
    traces = []
    for index, row in enumerate(corpus):
        img = np.load(path / f"{row['frame']}.npy", allow_pickle=False)
        if digest(img) != row["image_sha256"]:
            raise RuntimeError(f"Changed input frame: {row['frame']}")
        started = time.perf_counter()
        blob, transform = detector.prepare(img)
        preprocessed = time.perf_counter()
        stages = {}
        result = detector.forward(blob, timings=stages)
        inferred = time.perf_counter()
        output = detector.decode_output(result, img.shape, transform)
        finished = time.perf_counter()
        trace = {"eligible": [], "nms_kept": []}
        detector.decode_output(result, img.shape, transform, trace=trace)
        for name, value in stages.items():
            batch[name].append(value)
        batch["preprocess_ms"].append((preprocessed - started) * 1000)
        batch["postprocess_ms"].append((finished - inferred) * 1000)
        batch["total_ms"].append((finished - started) * 1000)
        raw[index] = result[0]
        prep_hashes.append(digest(blob))
        detections.append(output)
        traces.append(trace)
    return {"timings": {name: summary(values) for name, values in batch.items()},
            "calls": len(corpus), "detector_fps": 1000 * len(corpus) / sum(batch["total_ms"]),
            "prepared_sha256": prep_hashes, "detections": detections, "trace": traces}


def worker_main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("backend", choices=FIREWATCH_BACKENDS)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    path, backend = args.directory.resolve(), args.backend
    corpus = json.loads((path / "corpus.json").read_text(encoding="utf-8"))["frames"]
    warm = np.load(path / f"{corpus[0]['frame']}.npy", allow_pickle=False)
    raw = np.lib.format.open_memmap(path / f"{backend}.npy", mode="w+", dtype=np.float32,
                                    shape=(RUNS, len(corpus), 6, 8400))
    runs = []
    with gpu_monitor() as vram:
        for i in range(RUNS):
            start = time.perf_counter()
            detector = FireDetector(backend=backend)
            startup_ms = (time.perf_counter() - start) * 1000
            blob, _ = detector.prepare(warm)
            start = time.perf_counter()
            detector.forward(blob)
            first_ms = (time.perf_counter() - start) * 1000
            for _ in range(WARMUP - 1):
                detector.forward(blob)
            run = timed_run(detector, path, corpus, raw[i])
            run.update(session_start_ms=startup_ms, first_forward_ms=first_ms, warmup_calls=WARMUP)
            runs.append(run)
            del detector
    peak_ram = process_memory()
    placement = prove_placement(path, blob) if backend == "ort_cuda" else None
    save(path / f"{backend}.json", {"backend": backend, "runs": runs, "peak_ram": peak_ram,
                                   "device_vram_bytes": {"baseline": vram[0], "peak": max(vram)},
                                   "placement": placement})


def iou(left, right):
    overlap = max(0., min(left[2], right[2]) - max(left[0], right[0])) * max(
        0., min(left[3], right[3]) - max(left[1], right[1]))
    area = lambda box: (box[2] - box[0]) * (box[3] - box[1])
    return overlap / (area(left) + area(right) - overlap)


def compare(path, reference, candidate):
    first = np.load(path / "opencv_cpu.npy", mmap_mode="r")
    second = np.load(path / f"{candidate['backend']}.npy", mmap_mode="r")
    counts = Counter()
    scores, overlap, box_errors, raw_scores, raw_coords = [], [], [], [], []
    for i, (left, right) in enumerate(zip(reference["runs"], candidate["runs"], strict=True)):
        if left["prepared_sha256"] != right["prepared_sha256"]:
            raise RuntimeError("Preprocessing hashes differ")
        for j, (expected, actual) in enumerate(zip(left["detections"], right["detections"], strict=True)):
            diff = np.abs(first[i, j] - second[i, j])
            raw_coords.append(float(diff[:4].max()))
            raw_scores.append(float(diff[4:].max()))
            if len(expected) != len(actual):
                counts["count_differences"] += 1
            if Counter(d[0] for d in expected) != Counter(d[0] for d in actual):
                counts["class_count_differences"] += 1
            trace0, trace1 = left["trace"][j], right["trace"][j]
            if trace0["eligible"] != trace1["eligible"]:
                counts["threshold_candidate_differences"] += 1
            elif set(map(tuple, trace0["nms_kept"])) != set(map(tuple, trace1["nms_kept"])):
                counts["nms_differences_with_equal_candidates"] += 1
            remaining = list(actual)
            for cls, score, box in expected:
                matches = [(iou(box, d[2]), k) for k, d in enumerate(remaining) if d[0] == cls]
                if not matches:
                    continue
                value, k = max(matches)
                other = remaining.pop(k)
                delta = abs(score - other[1])
                pixels = max(abs(a - b) for a, b in zip(box, other[2]))
                scores.append(delta)
                overlap.append(value)
                box_errors.append(pixels)
                if delta > .001 or (value < .99 and pixels > 1.):
                    counts["matched_boxes_outside_gate"] += 1
    return {"differences": dict.fromkeys(("count_differences", "class_count_differences",
                "threshold_candidate_differences", "nms_differences_with_equal_candidates",
                "matched_boxes_outside_gate"), 0) | dict(counts),
            "matched_boxes": len(scores), "raw_max_coordinate_delta": max(raw_coords),
            "raw_max_score_delta": max(raw_scores), "max_detection_confidence_delta": max(scores, default=None),
            "min_box_iou": min(overlap, default=None), "max_box_error_pixels": max(box_errors, default=None)}


def benchmark():
    RESULTS.mkdir(parents=True, exist_ok=True)
    prepare_corpus(RESULTS)
    args = [str(RESULTS)]
    for backend in FIREWATCH_BACKENDS:
        if backend == "ort_cuda":
            script = [str(ROOT / "scripts/run_firewatch_candidate.py"), "benchmark-worker", backend]
        else:
            script = [str(Path(__file__).resolve()), "--worker", backend]
        subprocess.run([sys.executable, "-B", *script, *args], cwd=ROOT, check=True)
    report(RESULTS)


def report(path):
    backends = [json.loads((path / f"{name}.json").read_text(encoding="utf-8")) for name in FIREWATCH_BACKENDS]
    reference = backends[0]
    comparisons = {b["backend"]: compare(path, reference, b) for b in backends[1:]}
    baseline = reference["runs"][0]
    categories = Counter()
    raw = np.load(path / "opencv_cpu.npy", mmap_mode="r")[0]
    manifest = json.loads((path / "corpus.json").read_text(encoding="utf-8"))["frames"]
    for result, trace, output, sample in zip(baseline["detections"], baseline["trace"], raw, manifest, strict=True):
        categories["independent_fire_images"] += sample["source"] != "recording"
        categories["no_detections"] += not result
        categories["smoke_detections"] += any(d[0] == 0 for d in result)
        categories["fire_detections"] += any(d[0] == 1 for d in result)
        categories["nms_suppression"] += len(trace["eligible"]) > len(trace["nms_kept"])
        winner = output[4:].argmax(axis=0)
        scores = output[4:, :].max(axis=0)
        categories["within_0.005_of_threshold"] += bool(np.any(np.abs(scores - np.where(winner == 0, .5, .4)) <= .005))
    result = {"reference_corpus_categories": dict(categories), "parity": comparisons, "backends": backends}
    for backend in result["backends"]:
        for run in backend["runs"]:
            for key in ("trace", "detections", "prepared_sha256"):
                del run[key]
    save(path / "summary.json", result)
    print(f"Benchmark summary: {path / 'summary.json'}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        worker_main(sys.argv[2:])
    else:
        benchmark()

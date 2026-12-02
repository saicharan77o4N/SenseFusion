"""Offline exploratory tiled vs full-frame comparison, not production inference."""
import json
from pathlib import Path
import sys
import time
from datetime import datetime, timezone

# Make direct execution independent of the caller's working directory.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import cv2
import numpy as np
from src.perception.fire_detector import FireDetector, letterbox, decode

ROOT = PROJECT_ROOT / "outputs" / "fire_detection_experiment"

def positions(length):
    if length <= 640:
        return [0]
    result = list(range(0, length - 640 + 1, 512))
    if result[-1] != length - 640:
        result.append(length - 640)
    return result

def global_nms(boxes):
    kept = []
    for label in ("fire", "smoke"):
        group = [b for b in boxes if b[0] == label]
        if not group:
            continue
        xywh = [[b[2], b[3], b[4]-b[2], b[5]-b[3]] for b in group]
        ids = cv2.dnn.NMSBoxes(xywh, [b[1] for b in group], 0.0, 0.7)
        kept.extend(group[int(i)] for i in np.asarray(ids).reshape(-1))
    return kept

def run(detector, image, tiled):
    h, w = image.shape[:2]
    tiles = [(x, y, image[y:min(y+640,h), x:min(x+640,w)]) for y in positions(h) for x in positions(w)] if tiled else [(0, 0, image)]
    start = time.perf_counter()
    boxes = []
    for x, y, tile in tiles:
        padded, transform = letterbox(tile, detector.size)
        detector.net.setInput(cv2.dnn.blobFromImage(padded, 1/255.0, swapRB=True))
        raw = detector.net.forward()
        decoded = decode(raw, tile.shape, transform, detector.names, {"fire": 0.15, "smoke": 0.5}, 0.7)
        boxes.extend((detector.names[c], score, x+b[0], y+b[1], x+b[2], y+b[3]) for c, score, b in decoded)
    boxes = global_nms(boxes)
    return boxes, (time.perf_counter()-start)*1000, len(tiles)

def main():
    # Separate runs protect previous results from accidental overwrite.
    run_dir = ROOT / datetime.now(timezone.utc).strftime("run_%Y%m%dT%H%M%S_%fZ")
    run_dir.mkdir(parents=True, exist_ok=False)
    cap = cv2.VideoCapture(str(PROJECT_ROOT / "data/rgb/fire_scene_01.mp4"))
    if not cap.isOpened():
        cap.release()
        raise FileNotFoundError("Cannot open data/rgb/fire_scene_01.mp4")
    all_results = []
    try:
        for model, config in (("firewatch", "config/fire_perception.json"), ("cctv", "config/fire_cctv_candidate.json")):
            detector = FireDetector(PROJECT_ROOT / config)
            for index in (0, 900, 1800, 2700, 3600, 4500, 5400):
                cap.set(cv2.CAP_PROP_POS_FRAMES, index)
                ok, image = cap.read()
                if not ok:
                    raise ValueError(f"Cannot read {index}")
                for tiled in (False, True):
                    boxes, latency, tiles = run(detector, image, tiled)
                    for threshold in (0.15, 0.25, 0.4):
                        selected = [b for b in boxes if b[0] != "fire" or b[1] >= threshold]
                        canvas = image.copy()
                        for label, conf, x1, y1, x2, y2 in selected:
                            color = (0, 0, 255) if label == "fire" else (0, 255, 255)
                            cv2.rectangle(canvas, (round(x1), round(y1)), (round(x2), round(y2)), color, 2)
                            cv2.putText(canvas, f"{label} {conf:.2f}", (round(x1), max(15, round(y1)-4)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)
                        mode = "tiles" if tiled else "full"
                        if not cv2.imwrite(str(run_dir / f"{model}_{index}_{mode}_{threshold:.2f}.jpg"), canvas):
                            raise OSError("Could not write annotated image")
                        fires = [round(b[1], 3) for b in selected if b[0] == "fire"]
                        all_results.append({"model": model, "frame": index, "mode": mode, "threshold": threshold, "fire_confidences": fires, "latency_ms": latency, "tiles": tiles})
                    print(model,index,"tiled" if tiled else "full","ms",round(latency,1),"fire",[round(b[1],3) for b in boxes if b[0]=="fire"],flush=True)
    finally:
        cap.release()
    (run_dir / "results.json").write_text(json.dumps(all_results, indent=2), encoding="utf-8")
    print(f"Results: {run_dir}")

if __name__ == "__main__":
    main()

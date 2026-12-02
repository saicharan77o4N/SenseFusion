"""Colour-only diagnostics: these masks are not validated heat measurements."""
from pathlib import Path
import json
import time
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs/thermal_perception/palette_investigation"
OUT.mkdir(parents=True, exist_ok=True)
cap = cv2.VideoCapture(str(ROOT / "data/thermal/fire_scene_01.mp4"))
fps = cap.get(cv2.CAP_PROP_FPS)
rows = []
try:
    for idx in (0, 900, 1800, 2700, 3600, 4500, 5400):
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if not ok:
            raise RuntimeError(f"Cannot read frame {idx}")
        start = time.perf_counter()
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        h, s, v = cv2.split(hsv)
        chromatic = (s >= 50) & (v >= 40)
        bands = {
            "red": chromatic & ((h < 10) | (h >= 170)),
            "orange_yellow": chromatic & (h >= 10) & (h < 35),
            "green": chromatic & (h >= 35) & (h < 85),
            "cyan": chromatic & (h >= 85) & (h < 100),
            "blue": chromatic & (h >= 100) & (h < 140),
            "magenta": chromatic & (h >= 140) & (h < 170),
            "low_saturation_or_dark": ~chromatic,
        }
        # Colour-only green/cyan exploratory segmentation. No heat ordering is assumed.
        mask = ((bands['green'] | bands['cyan']).astype(np.uint8) * 255)
        kernel = np.ones((3, 3), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
        n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
        filtered = np.zeros_like(mask)
        annotated = frame.copy()
        areas = []
        for component in range(1, n):
            x, y, w, hgt, area = stats[component]
            if area >= 25:
                filtered[labels == component] = 255
                cv2.rectangle(annotated, (x, y), (x+w-1, y+hgt-1), (255, 255, 255), 1)
                areas.append(int(area))
        elapsed = (time.perf_counter() - start) * 1000
        cv2.putText(annotated, 'COLOR REGIONS ONLY - NOT VERIFIED HEAT', (8, 20), cv2.FONT_HERSHEY_SIMPLEX, .43, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.imwrite(str(OUT / f'color_mask_{idx:04}.png'), filtered)
        cv2.imwrite(str(OUT / f'color_regions_{idx:04}.png'), annotated)
        rows.append({'frame': idx, 'time_seconds': idx/fps,
                     'hue_fractions': {k:round(float(val.mean()), 4) for k,val in bands.items()},
                     'regions':len(areas), 'coverage':round(float((filtered > 0).mean()), 5),
                     'processing_ms':round(elapsed, 2)})
finally:
    cap.release()
result = {'disclaimer':'Green/cyan colour regions only, not validated hotspot candidates; image hue ranges vary with compression and conversion.', 'fps':fps, 'frames':rows}
(OUT / 'results.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
print(json.dumps(result, indent=2))

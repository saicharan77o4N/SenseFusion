"""Evaluate independent FLAME 3 TIFFs; labels are used only after inference."""
import argparse
import json
from pathlib import Path
import statistics
import sys

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.acquisition.radiometric_sensor import read_radiometric_tiff
from src.perception.radiometric_detector import RadiometricDetector


def save(path, image):
    ok, data = cv2.imencode('.png', image)
    if not ok:
        raise RuntimeError(f'Failed to encode {path}')
    path.write_bytes(data.tobytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, default=ROOT / 'data/flame3/sycan_24/manifest.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'outputs/radiometric_perception')
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    detectors = {t: RadiometricDetector(threshold_c=t) for t in (60, 80, 100, 150)}
    rows = []
    for pair in manifest['pairs']:
        path = ROOT / pair['thermal_tiff']['path']
        # Publisher label is not passed to the reader or detector.
        stamp = pair['thermal_jpg']['exif_time_fields'].get('DateTimeOriginal')
        frame = read_radiometric_tiff(path, 'flame3_thermal', pair['thermal_tiff']['source_url'], stamp)
        a = frame.temperature_c
        finite = np.isfinite(a)
        # Display only: fixed 0–200 C scale, not a replacement for float data.
        scaled = np.zeros(a.shape, np.uint8)
        scaled[finite] = np.clip(a[finite] / 200 * 255, 0, 255).astype(np.uint8)
        visual = cv2.applyColorMap(scaled, cv2.COLORMAP_INFERNO)
        visual[~finite] = (255, 0, 255)
        key = f"{pair['class'].replace(' ', '_')}_{pair['id']}"
        save(out / f'{key}_original.png', visual)
        outcomes = {}
        for threshold, detector in detectors.items():
            evidence = detector.process(frame)
            if evidence.status != 'success':
                raise RuntimeError(f'{key}: {evidence.error}')
            annotated = visual.copy()
            for candidate in evidence.candidates:
                x1, y1, x2, y2 = candidate.bbox_xyxy
                cv2.rectangle(annotated, (x1, y1), (x2 - 1, y2 - 1), (255, 255, 255), 1)
            cv2.putText(annotated, f'Experimental {threshold} C regions', (5, 16), cv2.FONT_HERSHEY_SIMPLEX, .4, (255, 255, 255), 1)
            save(out / f'{key}_{threshold}_mask.png', evidence.hotspot_mask)
            save(out / f'{key}_{threshold}_annotated.png', annotated)
            outcomes[str(threshold)] = {'detected':bool(evidence.candidates), 'regions':len(evidence.candidates),
                'quality':evidence.quality, 'latency_ms':evidence.latency_ms}
        rows.append({'id':pair['id'], 'publisher_label':pair['class'], 'source':pair['thermal_tiff']['path'], 'timestamp':stamp, 'outcomes':outcomes})
    summary = {}
    for threshold in detectors:
        entries = [(r['publisher_label'], r['outcomes'][str(threshold)]) for r in rows]
        summary[str(threshold)] = {'fire_with_regions':sum(label == 'Fire' and v['detected'] for label,v in entries),
            'fire_without_regions':sum(label == 'Fire' and not v['detected'] for label,v in entries),
            'no_fire_with_regions':sum(label == 'No Fire' and v['detected'] for label,v in entries),
            'no_fire_without_regions':sum(label == 'No Fire' and not v['detected'] for label,v in entries),
            'median_latency_ms':statistics.median(v['latency_ms'] for _,v in entries)}
    report = {'purpose':'Exploratory image-level comparison; hotspots are not confirmed fire and pixel localization is not evaluated.',
              'display':'Visualizations use fixed 0–200 C display scaling; raw TIFFs remain unchanged.',
              'summary':summary, 'samples':rows}
    (out / 'results.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()

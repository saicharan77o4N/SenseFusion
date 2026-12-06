"""Bounded feature tracking probe, not a metric trajectory reconstruction."""
import argparse
import json
from pathlib import Path
import sys

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.acquisition.ignite import IgniteClip


def background_motion(previous, current):
    """Fit distributed, round-trip-consistent tracks in the central field of view."""
    mask = np.zeros_like(previous)
    mask[62:488, 130:810] = 255
    start = cv2.goodFeaturesToTrack(previous, 700, .012, 9, mask=mask)
    if start is None:
        return None
    tracked, forward, _ = cv2.calcOpticalFlowPyrLK(previous, current, start, None)
    if tracked is None:
        return None
    recovered, backward, _ = cv2.calcOpticalFlowPyrLK(current, previous, tracked, None)
    if recovered is None:
        return None
    valid = (forward.ravel() == 1) & (backward.ravel() == 1) & (np.linalg.norm(start - recovered, axis=2).ravel() < 1.25)
    a, b = start[valid, 0], tracked[valid, 0]
    if len(a) < 40:
        return None
    transform, mask = cv2.estimateAffinePartial2D(a, b, method=cv2.RANSAC, ransacReprojThreshold=2.)
    if transform is None:
        return None
    keep = mask.ravel().astype(bool)
    cells = {(int(x // 160), int(y // 135)) for x, y in a[keep]}
    if keep.sum() < 35 or keep.mean() < .45 or len(cells) < 6:
        return None
    center = np.array([480., 270.])
    shift = transform[:, :2] @ center + transform[:, 2] - center
    angle = np.arctan2(transform[1, 0], transform[0, 0])
    scale = np.linalg.norm(transform[:, 0])
    return shift, float(angle), float(scale), float(keep.mean())


def write_motion_profile(cap, path):
    cv2.setRNGSeed(43)
    cv2.setNumThreads(4)
    previous = None
    position = np.array([18., 19., 2.])
    yaw = 0.
    rows = []
    for index in range(2250):
        if not cap.grab():
            raise ValueError(f'Unable to decode frame {index}')
        if index % 18:
            continue
        ok, frame = cap.retrieve()
        if not ok:
            raise ValueError(f'Unable to retrieve frame {index}')
        current = cv2.cvtColor(cv2.resize(frame, (960, 540), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        motion = background_motion(previous, current) if previous is not None else None
        state, ratio = 'indeterminate', None
        if motion is not None:
            shift, turn, scale, ratio = motion
            state = 'low_image_motion' if np.linalg.norm(shift) < 1.6 and abs(turn) < .004 and abs(scale - 1) < .006 else 'image_motion'
            if state == 'image_motion':
                delta = np.array([-shift[0], shift[1], (1.0 - scale) * 90.]) * .009
                magnitude = np.linalg.norm(delta)
                position += delta * min(1., .12 / max(magnitude, 1e-9))
                yaw = float(np.remainder(yaw - np.clip(turn, -.07, .07) + np.pi, 2 * np.pi) - np.pi)
        rows.append(dict(timestamp_ns=index * 1_000_000_000 // 30, position_m=position.round(7).tolist(),
                         yaw_rad=round(yaw, 7), motion=state, inlier_fraction=None if ratio is None else round(ratio, 3)))
        previous = current
    path.write_text('[\n  ' + ',\n  '.join(json.dumps(row) for row in rows) + '\n]\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('dataset_root', type=Path)
    parser.add_argument('--profile', type=Path, help='Write a deterministic image-motion simulation profile')
    args = parser.parse_args()
    clip = IgniteClip(args.dataset_root)
    cap = cv2.VideoCapture(str(clip.rgb_path))
    if not cap.isOpened():
        raise ValueError('Cannot open RGB video')
    try:
        if args.profile:
            write_motion_profile(cap, args.profile)
            return
        metadata = {'fps': cap.get(cv2.CAP_PROP_FPS), 'frames': int(cap.get(cv2.CAP_PROP_FRAME_COUNT)),
                    'width': int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), 'height': int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))}
        rows = []
        for second in (0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 74):
            cap.set(cv2.CAP_PROP_POS_MSEC, second * 1000)
            ok, frame = cap.read()
            cap.set(cv2.CAP_PROP_POS_MSEC, (second + .2) * 1000)
            ok2, next_frame = cap.read()
            if not ok or not ok2: raise ValueError(f'Unable to decode at {second} s')
            a = cv2.cvtColor(cv2.resize(frame, (960, 540)), cv2.COLOR_BGR2GRAY)
            b = cv2.cvtColor(cv2.resize(next_frame, (960, 540)), cv2.COLOR_BGR2GRAY)
            points = cv2.goodFeaturesToTrack(a, maxCorners=500, qualityLevel=.01, minDistance=8)
            if points is None:
                rows.append({'second': second, 'features': 0, 'tracked': 0})
                continue
            tracked, status, _ = cv2.calcOpticalFlowPyrLK(a, b, points, None)
            valid = status.ravel() == 1
            displacement = np.linalg.norm(tracked[valid] - points[valid], axis=2).ravel()
            rows.append({'second': second, 'features': len(points), 'tracked': int(valid.sum()),
                         'median_displacement_px_at_960': float(np.median(displacement)) if len(displacement) else None,
                         'laplacian_variance': float(cv2.Laplacian(a, cv2.CV_64F).var())})
        first = clip.read_thermal(clip.samples[0])
        print(json.dumps({'rgb': metadata, 'thermal_measurements': len(clip.samples),
                          'first_thermal_ns': clip.samples[0].timestamp_ns,
                          'last_thermal_ns': clip.samples[-1].timestamp_ns,
                          'first_tiff_shape': first.shape, 'first_tiff_dtype': str(first.dtype),
                          'motion_probe': rows}, indent=2))
    finally:
        cap.release()


if __name__ == '__main__':
    main()

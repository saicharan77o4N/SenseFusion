"""Verify the pinned original 2020 Kalibr artifacts without altering navigation."""
import ast
import hashlib
import json
from pathlib import Path
import re

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "config/calibration/newer_college_2020"
FILES = {
    "results-ouster_imu-cam_2020-03-11-10-05-35_0.txt": "c93033d8b56e03a7d99a1f647e8e0475c7653a4a",
    "camchain-ouster_imu-cam-rooster_2020-03-11-10-05-35_0.yaml": "51e75b93b31090a2185e2cf03f7d6a4ee7d48f65",
}


def verify(directory=DIR):
    contents = {}
    hashes = {}
    for name, expected in FILES.items():
        raw = (directory / name).read_bytes()
        blob = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
        if blob != expected:
            raise ValueError(f"Unexpected Git blob for {name}")
        contents[name] = raw.decode("utf-8")
        hashes[name] = {"bytes": len(raw), "git_blob_sha1": blob,
                        "sha256": hashlib.sha256(raw).hexdigest()}
    report, yaml = (contents[name] for name in FILES)
    blocks = re.split(r"(?m)^cam[01]:\s*$", yaml)[1:]

    def matrix(block, key):
        found = re.search(r"(?m)^  " + key + r":\s*\n((?:  - \[[^\n]+\]\s*\n){4})", block)
        if not found:
            raise ValueError(f"Missing matrix {key}")
        return np.array([ast.literal_eval(line.strip()[2:]) for line in found.group(1).splitlines()])

    transforms = [matrix(block, "T_cam_imu") for block in blocks]
    baseline = matrix(blocks[1], "T_cn_cnm1")
    match = re.search(r"T_ci:  \(imu to cam0\): \[m\]\s*\n((?:[^\n]+\n){4})", report)
    inverse = re.search(r"T_ic:  \(cam0 to imu\): \[m\]\s*\n((?:[^\n]+\n){4})", report)
    if not match or not inverse or "t_imu = t_cam + shift" not in report:
        raise ValueError("Missing direction or timestamp convention")

    def report_matrix(match):
        return np.array([[float(v) for v in line.strip().strip("[]").split()]
                         for line in match.group(1).splitlines()])

    shift = float(re.search(r"(?m)^  timeshift_cam_imu: (.+)$", blocks[0]).group(1))
    report_shift = float(re.search(r"timeshift cam0 to imu0:.*\n([^\n]+)", report).group(1))
    errors = {
        "report_forward_max_abs": float(np.max(np.abs(report_matrix(match) - transforms[0]))),
        "report_inverse_max_abs": float(np.max(np.abs(report_matrix(inverse) - np.linalg.inv(transforms[0])))),
        "rotation_orthogonality_max_abs": float(np.max(np.abs(transforms[0][:3, :3].T @ transforms[0][:3, :3] - np.eye(3)))),
        "rotation_determinant_error": float(abs(np.linalg.det(transforms[0][:3, :3]) - 1)),
        "stereo_composition_max_abs": float(np.max(np.abs(transforms[1] @ np.linalg.inv(transforms[0]) - baseline))),
        "report_shift_difference_s": abs(shift - report_shift),
    }
    if max(errors.values()) > 1e-7:
        raise ValueError(f"Inconsistent calibration artifacts: {errors}")
    return {"files": hashes, "T_cam0_imu": transforms[0].tolist(),
            "timeshift_cam0_imu_s": shift, "verification_errors": errors}


if __name__ == "__main__":
    print(json.dumps(verify(), indent=2))

"""Activate the audited ORT wheel only in this experimental Python process."""

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OVERLAY = ROOT / "outputs/firewatch-ort132/candidate"


def activate(overlay):
    path = Path(overlay).resolve(strict=True)
    if "onnxruntime" in sys.modules:
        raise RuntimeError("Activate the overlay before importing ONNX Runtime")
    if path.is_relative_to(Path(sys.prefix).resolve()) or not (path / "onnxruntime").is_dir():
        raise ValueError("Expected a GPU overlay outside the active Conda environment")
    sys.path.insert(0, str(path))
    import onnxruntime as ort

    if not Path(ort.__file__).resolve().is_relative_to(path) or ort.__version__ != "1.32.0":
        raise RuntimeError("Unexpected ONNX Runtime overlay origin or version")
    if "CUDAExecutionProvider" not in ort.get_available_providers():
        raise RuntimeError("Overlay does not expose the CUDA provider")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--overlay", type=Path, default=DEFAULT_OVERLAY)
    parser.add_argument("program", choices=("dashboard", "benchmark-worker", "smoke"))
    args, forwarded = parser.parse_known_args()
    sys.path.insert(0, str(ROOT))
    activate(args.overlay)
    if args.program == "dashboard":
        from dashboard.server import main

        main([*forwarded, "--firewatch-backend", "ort_cuda"])
    elif args.program == "benchmark-worker":
        from scripts.benchmark_firewatch_backends import worker_main

        worker_main(forwarded)
    else:
        from scripts.smoke_firewatch_candidate import main

        main()

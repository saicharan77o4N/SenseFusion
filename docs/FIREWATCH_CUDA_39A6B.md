# Step 39A.6B — Isolated FireWatch CUDA candidate

The dashboard still defaults to OpenCV CPU. The experimental launcher activates ONNX Runtime GPU only inside its own Python process. The backend uses the existing verified ONNX artifact, FP32 blob preparation, thresholds, class mapping, coordinate conversion, classwise NMS and 2 Hz default cadence. CUDA runs with TF32 disabled and explicit, synchronized tensor uploads and downloads. An unavailable requested provider or a session that selects CPU first is an error. The recorded runtime reports a FireWatch component error while other detectors can continue.

## Installation and activation

The wheel came from the official PyPI index. Its SHA-256 matched both the audit pin and PyPI metadata. [PyPI release files](https://pypi.org/project/onnxruntime-gpu/1.32.0/#files)

```text
onnxruntime_gpu-1.32.0-cp311-cp311-win_amd64.whl
eb141a4b6f49f76af1d0a7bcbc3ef7d55b63a8bcdb6ed0816765e1c20449a5f5
```

The active installation is `outputs/firewatch-ort132/candidate`, covered by the existing `outputs/` Git ignore rule. Pip used `--no-deps --target`. The Conda installation of `onnxruntime==1.32.0` remains in place for the normal launcher and the faster-whisper dependency. No CUDA toolkit or global environment changes are needed.

Windows CMD follow-up: the original Codex-created overlay was inaccessible from the operator's CMD session. The operator installed the same verified wheel into `outputs/firewatch-ort132/candidate_local`. Both installations are retained. Use `--overlay outputs\firewatch-ort132\candidate_local` before the program name for the operator's launch.

To recreate the overlay from the verified local wheel in a CMD batch session, choose a fresh target. The local temporary folder avoids inheriting the installer’s restricted temporary-directory ACL when Pip moves the staged files.

```bat
setlocal
set "ROOT=%CD%\outputs\firewatch-ort132"
if not exist "%ROOT%\scratch" mkdir "%ROOT%\scratch"
set "TEMP=%ROOT%\scratch"
set "TMP=%ROOT%\scratch"
.conda-env\python.exe -B -m pip install --isolated --no-cache-dir --no-deps --no-compile --target "%ROOT%\candidate-recreated" "%ROOT%\onnxruntime_gpu-1.32.0-cp311-cp311-win_amd64.whl"
endlocal
```

Run from the project root. The experimental server listens on a separate port in this example. Add `--overlay outputs\firewatch-ort132\candidate-recreated` before the program name if using the recreated target.

```bat
.conda-env\python.exe -B scripts\run_firewatch_candidate.py dashboard --port 8766
.conda-env\python.exe -B scripts\run_firewatch_candidate.py smoke
.conda-env\python.exe -B scripts\benchmark_firewatch_backends.py
```

Return to the baseline by stopping the candidate and launching `.conda-env\python.exe -B -m dashboard.server`. The normal launcher does not load anything from the overlay. The benchmark uses separate processes for the three backends and enables node profiling in a separate CUDA session, outside the timed runs.

## GPU execution and dependency smoke

The candidate loaded the approved GPU wheel from the isolated path and loaded CUDA 13.2 and cuDNN 9 from the installed PyTorch stack. The profiled FireWatch call assigned 239 recorded graph nodes to CUDA, including 88 convolutions and two fused matrix multiplies. The profile recorded no CPU node events for that call. The effective CUDA provider options reported `use_tf32=0`. ORT emitted a warning about an unregistered plug-in device and successfully used the wheel’s CUDA provider.

The recorded candidate smoke processed 180 decisions over 5.973 mission seconds. It produced 12 FireWatch, 30 YOLO person, one AST and 10 YAMNet successful outputs. FireWatch detections carried `ort_cuda` provenance. Separately, faster-whisper transcribed the existing staged distress clip with one segment while its VAD session used `CPUExecutionProvider` from the candidate ORT runtime.

## FireWatch comparison

Each backend ran three fresh sessions, with 30 untimed warm-up calls and 87 timed inputs per session. The corpus contains 75 RGB frames sampled across the recorded fire mission and 12 existing FLAME 3 fire-scene RGB images. The script records each decoded image's SHA-256 and rejects differing FP32 blob hashes across backends. FLAME 3 is a separate evaluation input and does not enter recorded mission replay. Results, hashes, raw tensors and the CUDA profile are in `outputs/firewatch-ort132/benchmark/`.

The ranges below span the three per-run P95 or throughput measurements. Total includes preparation, execution and decoding. It excludes file load, diagnostic tracing and mission orchestration. RAM is the Windows process peak working set. VRAM is the sampled peak for the whole device, including other processes.

| Measurement | OpenCV CPU | ORT CPU | ORT CUDA |
|---|---:|---:|---:|
| Preprocess P95, ms | 2.67–3.85 | 5.39–6.44 | 5.40–6.35 |
| Inference P95, ms | 65.59–90.35 | 79.37–86.28 | 14.92–18.22 |
| Upload / download P95, ms | — | — | 1.47–1.61 / 0.20–0.24 |
| Postprocess P95, ms | 0.60–0.68 | 0.83–0.94 | 0.94–1.02 |
| Total P95, ms | 68.68–94.06 | 84.99–93.05 | 22.23–25.49 |
| Isolated detector throughput, FPS | 13.78–15.30 | 13.59–13.75 | 44.72–50.11 |
| First model/session start, ms | 131.0 | 243.4 | 2,142.5 |
| First forward, ms | 73.9 | 63.7 | 710.3 |
| Later session starts, ms | 122.0–123.1 | 188.0–218.0 | 180.6–185.7 |
| Peak working set, MiB | 255 | 365 | 1,524 |
| Device-wide peak VRAM, MiB | 747 | 748 | 1,951 |

The baseline emitted smoke on 72 inputs and no detections on 15. NMS suppressed candidates on 67 inputs and 16 had a winning score within 0.005 of its threshold. The available fire-scene photos produced no accepted fire-class detections on any backend, so positive fire-class parity is still unverified. Controlled tests cover the shared classwise NMS and threshold paths.

| Parity against OpenCV CPU, 261 inputs per backend | ORT CPU | ORT CUDA |
|---|---:|---:|
| Count / class-count discrepancies | 0 / 0 | 0 / 0 |
| Threshold candidate / NMS discrepancies | 0 / 0 | 0 / 0 |
| Matched decoded boxes | 243 | 243 |
| Maximum raw score difference | 1.74e−5 | 1.56e−5 |
| Maximum raw model-space box-coordinate difference | 0.003571 | 0.004486 |
| Maximum decoded confidence difference | 1.19e−6 | 1.07e−6 |
| Minimum matched box IoU | 0.99999935 | 0.99999897 |
| Maximum decoded box-coordinate difference, px | 0.000550 | 0.000366 |

The short recorded candidate smoke reached 1.09× direct unpaced runtime throughput after startup. This run excluded browser playback and scheduled assessment load. Full paced replay, sustained lag and cross-model memory under concurrent video remain follow-up measurements.

The original environment passed all 663 Python and 18 frontend tests, TypeScript validation, the production build and `pip check`. A separate base-process probe resolved the unchanged CPU ONNX Runtime from the Conda directory and found no installed GPU distribution there.

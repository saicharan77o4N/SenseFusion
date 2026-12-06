# Windows CMD setup

Commands below assume the repository root is the current directory. Prerequisites: a 64-bit Windows machine, Miniconda/Anaconda available in CMD, network access for installation and dataset preparation, and sufficient storage. The validated environment used Python 3.11.18. Creating an environment or installing packages changes local state; these commands were documented, not run as part of the documentation update.

```cmd
conda create -p .conda-env python=3.11.18 pip
```

The perception dependency Ultralytics depends on PyTorch. For a compatible Windows x64 NVIDIA system, install the CUDA build before the requirements file so the default resolver does not select a CPU build:

```cmd
.conda-env\python.exe -m pip install "torch==2.15.0+cu132" --index-url https://download.pytorch.org/whl/cu132
.conda-env\python.exe -m pip install -r requirements.txt
.conda-env\python.exe -m pip check
```

Check driver and hardware compatibility first. For other systems or builds, use the [official PyTorch selector](https://pytorch.org/get-started/locally/) for Windows, pip and a supported compute platform; run its generated command using `.conda-env\python.exe -m pip` instead of bare `pip`. Then verify:

```cmd
.conda-env\python.exe -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available())"
```

The installed CUDA build is an environment observation, not a guarantee that identical wheels or drivers are available on another system. The local environment also has torchvision 0.29.2+cu132 and Pandas 3.1.2; Pandas is not a direct requirement of this code. The pinned dependencies were not installed into a clean environment during this update.

## Prepare data

Place licensed RGB and thermal recordings at `data\rgb\fire_scene_01.mp4` and `data\thermal\fire_scene_01.mp4`; the repository does not provide them. The following commands create or overwrite generated outputs. The two preparation scripts use the network; the Newer College script downloads selected ranges, not full archives.

```cmd
.conda-env\python.exe -B scripts\prepare_esc50.py
.conda-env\python.exe -m src.acquisition.simulate_environment
.conda-env\python.exe -m src.acquisition.simulate_audio
.conda-env\python.exe -B scripts\prepare_newer_college.py
.conda-env\python.exe -m src.acquisition.simulate_gps
```

The ESC-50 script is pinned to the source-manifest revision and retains original WAV bytes. The Newer College script validates existing files on rerun and enforces its per-run 500 MB transfer and extracted-data budget. Scripts and simulators use their documented defaults from the repository root. See `--help` for simulator settings. Confirm the applicable dataset licenses before downloading or sharing.

YOLO11n weights are Git-ignored. To obtain the official weights on a fresh machine, after reviewing the [Ultralytics license](https://www.ultralytics.com/license):

```cmd
if not exist models\vision mkdir models\vision
curl -L --fail -o models\vision\yolo11n.pt https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n.pt
certutil -hashfile models\vision\yolo11n.pt SHA256
```

Compare the SHA-256 with `config/perception.json`; the detector refuses a mismatch. Do not overwrite an existing weight without first verifying that it is disposable.

Experimental fire/smoke inference uses a separately configured FireWatch ONNX file with OpenCV DNN on CPU. Obtain the pinned `firewatch-yolo11s.onnx` release from [FireWatch v0.1.0](https://github.com/leskoont/firewatch/releases/tag/v0.1.0), save it as `models\vision\firewatch_yolo11s.onnx`, and verify SHA-256 against `config\fire_perception.json` before loading. Review AGPL-3.0 and dataset terms. See the [candidate review](FIRE_SMOKE_REVIEW.md) for limitations. Do not substitute untrusted PyTorch checkpoints.

The configured fire/smoke inference throttle defaults to 2 Hz; it is independent of the person detector's throttle and does not guarantee real-time performance.

The YAMNet acoustic detector uses the direct dependency `ai-edge-litert==2.4.1` on CPU; it was installed after a dependency-resolution dry run in the project environment. On a fresh machine, install `requirements.txt` as above, then download the official model into an empty target location and verify the checksum from `config\audio_perception.json`:

```cmd
if not exist models\audio mkdir models\audio
curl -L --fail -o models\audio\yamnet.tflite https://storage.googleapis.com/mediapipe-models/audio_classifier/yamnet/float32/1/yamnet.tflite
certutil -hashfile models\audio\yamnet.tflite SHA256
```

Do not overwrite an existing model without checking it first. `AudioDetector` reads the 521-label map embedded in the verified model. To reproduce the separate ESC-50 and synthetic-mission comparison:

```cmd
.conda-env\python.exe -B scripts\evaluate_audio_detection.py
```

The command needs the locally prepared 18 ESC-50 clips, generated mission WAV and its evaluation-only event JSON. The detector never reads the annotations. Scores are uncalibrated, and evaluation results are not rescue-domain accuracy.

The optional AST experiment requires the pinned `transformers` and `safetensors` dependencies in `requirements.txt`, the three pinned AST model artifacts identified in `config\ast_audio_perception.json`, and the separately licensed samples described in [AST_AUDIO_REVIEW.md](AST_AUDIO_REVIEW.md). The model was loaded from Safetensors with remote code disabled. `scripts\prepare_audio_demo_samples.py` and `scripts\prepare_drone_audio_samples.py` retrieve small source subsets; the Commons scream and speech files and the AST model must be obtained from their documented sources. Check existing files before downloading or overwriting them. A clean-machine reproduction of the entire optional evaluation has not been verified.

## Validate and replay

```cmd
.conda-env\python.exe -c "from src.acquisition.mission_config import load_config; from src.acquisition.mission_loader import preflight; print(preflight(load_config('config/missions/fire_scene_01.json'))); print(preflight(load_config('config/missions/newer_college_01.json')))"
.conda-env\python.exe -c "from src.acquisition.mission_loader import build_pipeline; p=build_pipeline('config/missions/fire_scene_01.json'); o=p.read(); print(o.environment.video.timestamp_seconds, o.audio_state); p.close()"
.conda-env\python.exe -c "from src.acquisition.mission_loader import build_pipeline; p=build_pipeline('config/missions/newer_college_01.json'); o=p.read(); print(o.timestamp_ns, o.lidar.point_count, o.imu_availability); p.close()"
.conda-env\python.exe -m src.acquisition.preview
.conda-env\python.exe -c "from src.acquisition.video_sensor import VideoSensor; from src.perception.rgb_detector import RGBDetector; s=VideoSensor('data/rgb/fire_scene_01.mp4','rgb'); d=RGBDetector(); r=d.infer(s.read()); print(d.device_name, r.status, len(r.detections), r.latency_ms); s.close()"
.conda-env\python.exe -m unittest discover -s tests -v
```

For full payload checks call `preflight(load_config(path), deep=True)`. Automatic video synchronization can take time and creates a pair-specific cache under `outputs/synchronization`. Preview controls: SPACE pauses/resumes, N advances while paused, Q or ESC exits. For application code use a context manager around `build_pipeline(...)` to ensure resources close on errors.
# Optional staged speech demonstration

For the experimental full fire replay benchmark, run `.conda-env\python.exe -B scripts\evaluate_perception_pipeline.py`. It enables optional Whisper for the benchmark, reads the separate demonstration WAV files, and writes results under `outputs\perception_pipeline`; it needs all existing models and recordings. The default `config\perception_pipeline.json` leaves Whisper disabled. Perception uses playback timestamps, not verified cross-sensor capture times. No evaluation annotations are used for inference.

After replay returns `None`, inspect `pipeline.final_speech_result` for the collected last asynchronous speech task. It may be skipped, stale or failed; it is not retroactively inserted into the video stream. Benchmark output separates model inference calls, raw acoustic matches and provisional episode IDs, and CUDA peak allocation spans the full mission.

Install the pinned direct dependencies in `requirements.txt` after reviewing their licenses. The optional faster-whisper dependency adds CTranslate2, ONNX Runtime and PyAV; use CPU INT8 and retain the existing CUDA PyTorch installation. Commands for the pinned model, Windows voice synthesis and evaluation are in [SPEECH_PERCEPTION.md](SPEECH_PERCEPTION.md). Model acquisition requires network access. The recordings are staged and not evidence of real distress.

Keep the Conda CPU ONNX Runtime distribution installed when using the optional recorded FireWatch CUDA launcher. The [CMD launcher and throughput reproduction](RECORDED_THROUGHPUT_39A6D.md) document the operator's `candidate_local` overlay and the optional profiler requirements.

## Build and launch the React dashboard

From the repository root in Windows CMD, use Node.js 24 and the project Conda interpreter.

```cmd
npm.cmd --prefix dashboard\frontend ci
npm.cmd --prefix dashboard\frontend test
npm.cmd --prefix dashboard\frontend run build
.conda-env\python.exe -B -m dashboard.server --port 8765 --optimized-playback
```

Open `http://127.0.0.1:8765/` for React or `http://127.0.0.1:8765/classic` for the independent fallback. Recharts 3.8.0 and React Is 19.3.1 are pinned locally. For the already installed CUDA candidate, launch instead with the existing isolated overlay.

```cmd
.conda-env\python.exe -B scripts\run_firewatch_candidate.py --overlay outputs\firewatch-ort132\candidate_local dashboard --port 8766 --optimized-playback --opencv-threads 4
```

In **Mission Overview**, select **Recorded fire perception** and choose **Analyzed frames** to view frame-bound boxes. **Native raw preview** uses independent video playback. Select the industrial demo to inspect the eight simulated modalities in **Sensor Intelligence**. Pause and open **Diagnostics → Inspect published decision JSON** for the full current decision. [Current dashboard usage and fullscreen controls](DASHBOARD_USER_GUIDE.md)

## Spatial dashboard

For IGNITE Flight 0001, set `SENSEFUSION_IGNITE_ROOT` to the prepared dataset root or keep it under the user's `IGNITE` home folder. Select **IGNITE — Hybrid fire-response drone**. The mission uses the existing RGB model weights and original TIFFs. [Launch and evaluation](IGNITE_43.md)

Select a recorded navigation mission or the industrial demo. The 2D view starts by default. Select **3D orbit** for the WebGL view. The demo offers a separate **Simulation scenario reference** view when its assessment is available. Requesting or cancelling a historical return applies at the next decision. Use **Single step** if paused.

The dashboard defaults to the measured dense simulated navigation profile. For comparison in Windows CMD, add `--simulation-navigation-profile baseline` to either dashboard launch command. No browser or Python environment change is required apart from installing the updated frontend lockfile.

```cmd
.conda-env\python.exe -B scripts\evaluate_navigation_40.py
.conda-env\python.exe -B scripts\evaluate_demo_mission.py --navigation-profile dense_plane
.conda-env\python.exe -B scripts\evaluate_spatial_dashboard_40.py
```

The short HTTP performance smoke uses the existing development `psutil` package. The scripts use local recordings and write generated packets under `outputs\`. [Evaluation details](SPATIAL_INTELLIGENCE_40.md)

## Interactive sensor fault injection

Launch the React dashboard with the build and launch commands above. Choose a mission, select **Play**, then open **Sensor Intelligence**. Use **Inject failure** or **Restore** for an individual modality. **Inject all supported failures** opens an inline confirmation. **Clear all operator overrides** preserves configured scheduled failures. When paused, **Single step** publishes the next decision. **Diagnostics → Operator actions** shows accepted and applied mission-relative times. **Rescue Intelligence** filters the existing report and expands individual entries within groups.

```cmd
.conda-env\python.exe -B scripts\evaluate_interactive_failures_41.py
.conda-env\python.exe -B scripts\evaluate_spatial_dashboard_40.py --paused-assessment
.conda-env\python.exe -B scripts\evaluate_recovery.py
```

The Step 41 evaluator uses the existing local recordings, FireWatch CPU by default and the configured dense simulator profile. It exports the Step 40 revision locally for comparison and writes `docs\INTERACTIVE_FAILURE_41_RESULTS.json`. [Step 41 contracts, supported sources and browser checklist](INTERACTIVE_FAILURE_CONTROLS_41.md)

## Step 42 regression and performance checks

Build the production frontend first. The performance script requires the existing local recordings, pinned CUDA overlay, `psutil` and `pynvml`. It can reuse existing full profiles. Use the Step 42 notes to collect a fresh set and interpret per-model timelines, compact polling, startup and memory measurements.

```cmd
.conda-env\python.exe -B scripts\evaluate_dashboard_42.py --overlay outputs\firewatch-ort132\candidate_local --recorded --slow-startup --simulation --output outputs\step42-review.json
.conda-env\python.exe -B scripts\evaluate_interactive_failures_41.py --output outputs\step42-interactive-failures.json
.conda-env\python.exe -B scripts\evaluate_spatial_dashboard_40.py --paused-assessment
```

The original and extended recorded navigation visualization, complete navigation outage, and recovery and continuity segment transitions remain pending manual checks for Step 44. [Step 42 measurements and reproduction](DASHBOARD_42.md)

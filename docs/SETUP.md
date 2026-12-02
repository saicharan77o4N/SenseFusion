# Windows CMD setup

Commands below assume the repository root is the current directory. Prerequisites: a 64-bit Windows machine, Miniconda/Anaconda available in CMD, network access for installation and dataset preparation, and sufficient storage. The validated environment used Python 3.11.18. Creating an environment or installing packages changes local state; these commands were documented, not run as part of the documentation update.

```cmd
conda create -p .conda-env python=3.11.18 pip
.conda-env\python.exe -m pip install -r requirements.txt
.conda-env\python.exe -m pip check
```

`requirements.txt` pins only the current direct acquisition dependencies. The validated environment also contains PyTorch 2.15.0+cu132 and torchvision 0.29.2+cu132, but acquisition does not require either. For a compatible Windows x64 NVIDIA system, the following optional command selects the observed PyTorch CUDA build from the official wheel index:

```cmd
.conda-env\python.exe -m pip install "torch==2.15.0+cu132" --index-url https://download.pytorch.org/whl/cu132
```

Check driver and hardware compatibility first. For other systems or builds, use the [official PyTorch selector](https://pytorch.org/get-started/locally/) for Windows, pip and a supported compute platform; run its generated command using `.conda-env\python.exe -m pip` instead of bare `pip`. Then verify:

```cmd
.conda-env\python.exe -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available())"
```

The installed CUDA build is an environment observation, not a guarantee that identical wheels or drivers are available on another system. Ultralytics and Pandas were present locally but are not imported by the implemented acquisition code and are not required here.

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

## Validate and replay

```cmd
.conda-env\python.exe -c "from src.acquisition.mission_config import load_config; from src.acquisition.mission_loader import preflight; print(preflight(load_config('config/missions/fire_scene_01.json'))); print(preflight(load_config('config/missions/newer_college_01.json')))"
.conda-env\python.exe -c "from src.acquisition.mission_loader import build_pipeline; p=build_pipeline('config/missions/fire_scene_01.json'); o=p.read(); print(o.environment.video.timestamp_seconds, o.audio_state); p.close()"
.conda-env\python.exe -c "from src.acquisition.mission_loader import build_pipeline; p=build_pipeline('config/missions/newer_college_01.json'); o=p.read(); print(o.timestamp_ns, o.lidar.point_count, o.imu_availability); p.close()"
.conda-env\python.exe -m src.acquisition.preview
.conda-env\python.exe -m unittest discover -s tests -v
```

For full payload checks call `preflight(load_config(path), deep=True)`. Automatic video synchronization can take time and creates a pair-specific cache under `outputs/synchronization`. Preview controls: SPACE pauses/resumes, N advances while paused, Q or ESC exits. For application code use a context manager around `build_pipeline(...)` to ensure resources close on errors.

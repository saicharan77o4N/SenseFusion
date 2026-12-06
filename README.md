# SenseFusion

SenseFusion is a prototype for adaptive multimodal intelligence for autonomous rescue drones. The implemented work currently focuses on acquisition and reproducible replay; it is not an operational rescue system.

Two separate datasets exercise the acquisition layer:

- **Fire mission:** RGB and thermal video, simulated CO/H₂S/oxygen and ambient temperature, and simulated mission audio. Video alignment is estimated, not verified capture synchronization.
- **Navigation experiment:** recorded Newer College LiDAR and IMU, plus reference-derived simulated local GPS-like positions. It is independent of the fire mission and is not synchronized with it.

SenseFusion provides causal replay, sensor reliability and recovery, evidence fusion, adaptive navigation, and a dashboard with shared playback. The IGNITE hybrid mission combines recorded RGB and original thermal TIFFs with independently simulated navigation. Its scheduled emergency stops camera delivery at 75 seconds and demonstrates a separately labeled reference return if the evidence-based route is blocked. The dashboard also supports local RGB-only MP4 mission import. See the [Step 43 submission results, cache, and port 8781 launch instructions](docs/IGNITE_43.md#final-submission).

```text
config/missions/       Versioned fire and navigation configurations
src/acquisition/       Readers, simulators, replay and pipeline composition
scripts/               Selective dataset preparation
tests/                 Built-in unittest suite
docs/                  Architecture, datasets, setup, progress and issues
data/                  Local data (excluded from Git)
outputs/               Generated synchronization cache (excluded from Git)
```

See [setup](docs/SETUP.md) for Windows CMD instructions, [architecture](docs/ARCHITECTURE.md) for interfaces, [datasets](docs/DATASETS.md) for provenance and licenses, [progress](docs/PROGRESS.md) for the roadmap, and the [issue register](docs/ISSUE_REGISTER.md) for known limitations. The direct acquisition dependencies are pinned in `requirements.txt`; CUDA-enabled PyTorch is optional for future work and installed separately.

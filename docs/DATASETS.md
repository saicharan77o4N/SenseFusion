# Dataset provenance and limitations

All data and generated outputs are excluded by `.gitignore`. Preserve the original local assets and obtain permission or licenses before redistribution.

## Fire mission

`data/rgb/fire_scene_01.mp4` and `data/thermal/fire_scene_01.mp4` are locally supplied video files. The repository does not contain authoritative source, license, or capture-synchronization metadata for this particular pair; do not infer either from the filenames. FPS-derived playback timestamps and automatic motion-based offsets do not verify simultaneous capture. Sources and redistribution rights must be confirmed separately.

`simulate_environment` produces separate gas and temperature CSVs with 186 rows at 1 Hz by default, seed 42, interpolated mission profiles and correlated noise. Each row identifies its simulated source and scenario. The values are illustrative, not measurements from the videos.

The simulated 186-second mono, 16 kHz audio is assembled from 18 [ESC-50](https://github.com/karolpiczak/ESC-50) clips. The source manifest pins revision `33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6` and retains individual source URLs, creator credits and licenses. ESC-50 as a whole is [CC BY-NC 3.0](https://github.com/karolpiczak/ESC-50/blob/master/LICENSE); its ESC-10 subset is CC BY 3.0, and individual-source terms are listed in the manifest. Credit Karol J. Piczak, *ESC: Dataset for Environmental Sound Classification*, ACM Multimedia 2015, DOI 10.1145/2733373.2806390, and applicable clip creators. The default seed is 42. Synthetic event ground truth is `data/audio/fire_scene_01_events.json`, separate from acquisition input.

## RGB person detection model

The local ignored model `models/vision/yolo11n.pt` is the pretrained YOLO11n detection model from [Ultralytics assets v8.3.0](https://github.com/ultralytics/assets/releases/tag/v8.3.0). SHA-256: `0ebbc80d4a7680d14987a577cd21342b65ecfd94632bd9a8da63ae6417644ee1`. The computed checksum identifies the local file; it is not an independently published checksum. `config/perception.json` records the source, COCO 80 supported labels, default person class, and settings. Ultralytics offers [AGPL-3.0 and enterprise licensing](https://www.ultralytics.com/license); review terms for the intended deployment. The official sample `https://ultralytics.com/images/bus.jpg` was used for testing (SHA-256 `c02019c4979c191eb739ddd944445ef408dad5679acab6fd520ef9d434bfbc63`).

## Independent navigation experiment

Fire/smoke model candidates, revisions, observed limitations and licensing are recorded in [FIRE_SMOKE_REVIEW.md](FIRE_SMOKE_REVIEW.md). The experimental FireWatch dual-class ONNX detector is separate from the earlier smoke-only probe.

The [Newer College Dataset](https://huggingface.co/datasets/ori-drs/newer_college_dataset), 2020 OS1-64 short experiment, is pinned at `c9e5403ac30a1ae35f66e3eff0bcb73ea7427cc3`. The preparation script obtains 100 original PCD scans using HTTP ranges, plus Ouster IMU CSV, reference poses, time offsets and calibration files. The generated local manifest records checksums, archive URLs, validation and provenance. The dataset card states CC BY-NC-SA 4.0. Attribute Ramezani et al., *The Newer College Dataset: Handheld LiDAR, Inertial and Vision with Ground Truth*, [arXiv:2003.05691](https://arxiv.org/abs/2003.05691), and retain applicable notices.

The scans are not motion corrected. LiDAR and IMU use the recorded experiment timeline; the official documentation describes stereo-rig ground-truth poses in the RS_C1 frame. Confirm pose-to-LiDAR transforms before comparing positions. The provided time-offset file concerns camera timing; it does not align navigation with fire video.

The simulated GPS CSV is generated from reference positions with linear interpolation and independent Gaussian noise: 5 Hz, horizontal σ 0.5 m, vertical σ 1.0 m, seed 42. It contains local Cartesian positions in the reference frame, not latitude/longitude or real GPS. It is reference-derived synthetic input, so evaluation design must account for that dependence. Reference poses remain separate from runtime inference inputs.

# Fire and smoke candidate review

The initial review below did not find a usable dual-class non-pickle artifact. The subsequent evaluation found two ONNX candidates and selected FireWatch as an **experimental** detector; the earlier assessment remains below as history. No third-party PyTorch checkpoint was loaded.

## Follow-up: dual-class ONNX candidates

### Focused small-flame experiment

Exploratory comparison only; production model and thresholds remain unchanged. Seven FLAME 2 frames (0, 900, 1800, 2700, 3600, 4500, 5400) were evaluated on CPU with the existing pinned FireWatch and CCTV-AI ONNX models. Full-frame inference was compared with 640×640 image tiles at nominal 20% overlap (512-pixel stride; final edge positions shift to cover the complete frame). CCTV tiles are letterboxed/resized to its static 320×320 model input. Tile coordinates were mapped to the original image and global classwise NMS used IoU 0.7. Smoke threshold stayed 0.5. One inference per image/mode was decoded at fire threshold 0.15; higher thresholds were applied to those results. Timings include inference and NMS, not image loading or annotated-image writing.

| Model | Mode | Fire boxes at 0.15 / 0.25 / 0.40 | Mean end-to-end latency |
|---|---|---:|---:|
| FireWatch | Full | 1 / 1 / 0 | 79.0 ms |
| FireWatch | Tiles | 8 / 4 / 2 | 594.2 ms |
| CCTV-AI | Full | 0 / 0 / 0 | 12.7 ms |
| CCTV-AI | Tiles | 3 / 0 / 0 | 75.0 ms |

For FireWatch at 0.15, frame 1800 yielded one tiled fire box at 0.177; frame 4500 yielded two at 0.440 and 0.221. The latter boxes align with small visible flame-like areas on inspection. Frame 900 produced two overlapping fire boxes around the same flame area despite global NMS; the 0.7 IoU threshold does not eliminate all cross-tile duplicates. Some low-score boxes, including in frame 0, are difficult to verify visually and may be false positives. Smoke boxes can also remain broad and overlapping. These observations are not labeled accuracy, precision, recall or verified false-alarm rates. Results and annotated images are in `outputs/fire_detection_experiment/`.

Licensed candidate controls were identified on Wikimedia Commons: [Fire fire flames](https://commons.wikimedia.org/wiki/File:Fire_fire_flames.jpg) (Jon Sullivan, public domain), [Fire flames](https://commons.wikimedia.org/wiki/File:Fire_flames.jpg) (Microrao, CC BY-SA 4.0), [Fire Flame](https://commons.wikimedia.org/wiki/File:Fire_Flame.jpg) (Dr. Chinchu C., CC BY 4.0), [Landscape of a wild forest](https://commons.wikimedia.org/wiki/File:Landscape_of_a_wild_forest.jpg) (SpessiG, CC0), and [Aerial view of national park forest](https://commons.wikimedia.org/wiki/File:Aerial_view_of_national_park_forest.jpg) (U.S. Fish and Wildlife Service, public domain). Their download attempt failed with a remote connection reset (WinError 10054), so none were evaluated; prominent-flame and negative-control performance remains unverified.

Recommendation: retain the existing full-frame production configuration pending labeled testing. Tiling FireWatch is a promising offline investigation for small flames but was roughly 7.5× slower in this limited run and generated duplicate/ambiguous boxes; do not lower production thresholds based on these unlabeled samples.

To rerun the exploratory comparison from the project root in Windows CMD (requires both pinned ONNX files and the local RGB video):

```cmd
.conda-env\python.exe -B scripts\evaluate_fire_detection.py
```

The evaluator also resolves paths from the script location when run from another directory. It uses `config/fire_perception.json` and `config/fire_cctv_candidate.json`, validates model hashes through `FireDetector`, and saves each run in a new timestamped subdirectory of `outputs/fire_detection_experiment/`. It does not alter production settings. Model weights and generated outputs are Git-ignored.

Provisional Step 21 hybrid strategy, not yet implemented or validated: full-frame smoke detection at 2 Hz, plus experimental tiled fire detection at 1 Hz or on demand with fire confidence 0.25. Overlapping tiled smoke boxes must not be treated as independent evidence. Validate temporal freshness, duplicate handling, negative controls and combined workload before adopting this strategy.

- **Selected: [FireWatch v0.1.0](https://github.com/leskoont/firewatch/releases/tag/v0.1.0)**, commit `beed9ae9d3cedf3101e73bdfda2b3772032f1e1a`. D-Fire-trained YOLO11s, AGPL-3.0; source dataset terms apply. Published and locally verified SHA-256 `1ab25ae6a26e711542e5b5e9670611476719532bc00ef1bd1a1657c01f24c2b4`. ONNX metadata maps 0 smoke, 1 fire; static RGB float32 1×3×640×640 input and output 1×6×8400. The repository reports related frames overlap between training and test splits; its published metrics are not a result on our video.
- **[CCTV-AI fire/smoke](https://huggingface.co/fiacecson20/cctv-ai-fire-smoke)**, revision `343990e42d99a5d27e9f35fc7c80880dc5f43f45`: SHA-256 `f2699b753e78be8d392bfa63e64bf102ea3ceb8b6086a59dfd8192b61a0c6fad` verified. Metadata maps 0 fire, 1 smoke; 1×3×320×320 input, 1×6×2100 output. Its model card claims MIT for the weights, notes Ultralytics AGPL implications and says source data is CC BY 4.0; verify applicable terms. It reports only 29 smoke validation instances.
- **[aryantyagiase](https://huggingface.co/aryantyagiase/yolov8-fire-smoke-detection)**, revision `4adc31e5869136b85a4bcd0e91ebc5f9fdd3c2ce`: local 8,388,608-byte ONNX matches published SHA-256 `aad73a66e59cc397495d3a216f484e24736580f588f77d7e667b95c7737dcca5`, but OpenCV could not parse it; its exact 8 MiB length raises a possible truncation concern, not a confirmed cause. The card describes fire and smoke and 416-pixel training; it does not clearly specify model licensing. No inference was run.

At thresholds 0.4 fire / 0.5 smoke and 0.7 IoU, OpenCV DNN CPU inference on seven sampled frames produced smoke detections on 5/7 frames for FireWatch and 2/7 for CCTV-AI. Neither produced a fire detection, including on images with small visible flames. In frame 1800 FireWatch's box covers a visible plume; in frame 4500 a broad box covers smoke and substantial background. These are qualitative observations, not accuracy statistics, and do not establish whether any unlabelled box is a false positive. FireWatch was chosen for its documented D-Fire provenance, verifiable release, and observed smoke coverage, despite slower CPU inference and missed small flames. No rescue-domain reliability claim is made.

End-to-end CPU timing including preprocessing and NMS on this machine: FireWatch model load 106.3 ms, first inference 282.2 ms, subsequent 250.3–284.6 ms; CCTV-AI load 36.0 ms, first 27.9 ms, subsequent 23.6–28.4 ms. OpenCV DNN CPU does not report PyTorch GPU allocation metrics. Annotated comparisons are under `outputs/fire_smoke_comparison/`. Current OpenCV graph-engine logs a warning that target selection is not supported; no GPU inference is claimed. Synthetic tests cover letterboxing, coordinate conversion, scores, classwise NMS, errors and throttling; numerical parity with the publisher's ONNX Runtime pipeline has not been measured.

The fire detector defaults to 2 Hz of playback-time throttling, adjusted from 5 Hz to reflect observed CPU latency. This setting limits requested inference frequency; it does not guarantee real-time throughput under load. The separate RGB person detector retains its own settings.

| Candidate | Evidence and decision |
|---|---|
| [TianchenGuan FireSmockDetect](https://huggingface.co/TianchenGuan/FireSmockDetect-models) | Revision `72fa71650cdaced5b9fd712e7df8a0ff4dc846ec`. YOLO11n ONNX export is smoke-only, trained on pyro-sdis and D-Fire per the model card. AGPL-3.0; source dataset licenses remain applicable. The model card describes a 1280-pixel input and emphasizes domain-specific thresholds. The ONNX file is not a PyTorch pickle. |
| [rabahdev fire-smoke-yolov8n](https://huggingface.co/rabahdev/fire-smoke-yolov8n) | Revision `13017fe8af477c25f5298d168e2dfede4b000753`; model card reports D-Fire, class 0 smoke / 1 fire and AGPL-3.0. Only `best.pt` and `last.pt` were found. Published LFS SHA-256 for `best.pt`: `b91633799ceb052c814b4f8b77a37efc9a40f002d528df97d74463585fa4f28f`. The card suggests Ultralytics compatibility but compatibility has not been tested; checkpoints were not downloaded or deserialized. |
| [andreasN78 fire-smoke-detection-yolov8](https://github.com/andreasN78/fire-smoke-detection-yolov8) | Revision `f71f4b991b27062f76b9262ca209202e67f44025`; README describes YOLOv8s with custom and Roboflow fire-wrpgm data. Repository code is MIT; README states model uses Ultralytics AGPL-3.0. Its `data.yaml` lists three classes: Fire, default, smoke, despite README describing two. Only `best.pt` was found; it was not downloaded or deserialized. Compatibility and artifact SHA-256 were not verified. |

## Smoke-only ONNX probe

Downloaded `v6A_y11n/v6A_y11n.onnx` at the pinned TianchenGuan revision; 11,108,812 bytes. Locally computed SHA-256 `a57792ebf357366d93c1ab01f9e9054c306ed2fad6cddf8df5fc2bd2df9005bf` matches the repository LFS SHA-256. A hash verifies file identity, not model safety or accuracy. The model was parsed with OpenCV DNN, not `torch.load`, and no third-party PyTorch checkpoint was opened.

The installed OpenCV build reported zero CUDA devices; ONNX Runtime and TFLite runtime were not installed. Therefore this was a CPU OpenCV probe, not a GPU or Ultralytics compatibility benchmark. Seven frames (0, 900, 1800, 2700, 3600, 4500, 5400) were sampled from the RGB video, using 1280 letterboxing, confidence 0.62 and IoU 0.7. This threshold is a reported INT8 validation operating point, not calibrated for this ONNX export or this video. Model load took 46.9 ms; first inference 159.7 ms; six later inferences 112.2–124.4 ms, mean 118.3 ms. PyTorch GPU allocation metrics are not applicable to OpenCV CPU inference.

One smoke box appeared in each of frames 2700 (0.704) and 4500 (0.773); none appeared in the other five sampled frames. Visual inspection shows large boxes encompassing visible smoke at 2700 and 4500, while visible smoke at frame 1800 received no box. The boxes include substantial non-smoke background. There are no reference annotations here, so these observations are qualitative and do not establish accuracy or a false-positive rate. Probe output images and code are under the ignored `outputs/smoke_candidate/` and `outputs/smoke_candidate_probe.py`.

An acceptable next step is to obtain a verifiable fire-and-smoke model in a non-pickle format with documented classes and licensing, then validate it and its runtime in a suitable isolated environment. No unsupported model should be presented as detecting both classes.

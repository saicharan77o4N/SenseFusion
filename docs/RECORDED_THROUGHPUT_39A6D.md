# Step 39A.6D — Recorded fire throughput

The operator verified both native videos at approximately 30 FPS, while the CUDA candidate initially processed at 0.65×. At a later sample the raw video showed 24.469 s, processed mission time was 9.810 s, video lead was 14.659 s and the playback controller reported 15.534 s of release lag. These are separate metrics.

## Launch and rollback

Use the operator-installed `candidate_local` overlay from CMD. It resolves to ONNX Runtime 1.32.0 and exposes CUDA. The original Codex-created overlay and the operator's installation are both preserved. Some installation directories that are readable by the operator are inaccessible from the managed shell, so automated performance runs use the readable audited `candidate` copy of the same wheel.

```bat
rem Optimized CUDA dashboard
.conda-env\python.exe -B scripts\run_firewatch_candidate.py --overlay outputs\firewatch-ort132\candidate_local dashboard --port 8766 --optimized-playback --opencv-threads 4

rem Default OpenCV CPU dashboard
.conda-env\python.exe -B -m dashboard.server
```

The optimized fire runtime reuses the validated JSON representation of the current tick when returning detached snapshots. The compact React request header `X-SenseFusion-Telemetry: compact` omits evidence bodies while retaining lifecycle, timestamps, assessment identity and optional camera metadata. For perception or navigation visualization, omit the header from `GET /api/status` to read the full current published tick without advancing it. Omit the header from an assessment command to receive the full report. Fetches should verify the mission clock and published timestamp before joining data. Compact batching coalesces intermediate responses, so a per-tick consumer should use full polls and cannot reconstruct skipped response bodies afterward.

Only optimized fire polls with compact telemetry and no JPEG camera session can batch. Navigation, JPEG and full telemetry polls stay single-tick. A batch processes at most four ticks and stops admitting additional ticks after 60 ms, at a due assessment, at a staged future tick or on termination. An individual blocking inference can run beyond that budget. A queued pause or stop executes after the active request returns. Polling explicitly while an assessment is already due now advances at most one tick, preserving the single-poll behavior and avoiding a burst over that assessment boundary. Paced releases still honor the nominal source deadline and 80% minimum inter-decision spacing.

## Reproduction

The harness uses the existing environment and the optional profiler dependencies `psutil==7.2.2` and `nvidia-ml-py==13.615.71`. The GPU path needs only the previously verified isolated ORT wheel and the installed PyTorch CUDA libraries. It warms each pipeline for 45 ticks plus an assessment, then restarts before measurement. Full runs stop at EOF. It makes loopback HTTP requests, issues normally due assessments and reads both MP4s concurrently in sequential byte ranges. This approximates native media delivery and leaves browser decoding and presentation outside the timing. Timings are inclusive unless stated otherwise. Do not add nested stage totals. GPU and VRAM measurements are device-wide.

```bat
.conda-env\python.exe -B scripts\profile_recorded_throughput.py cpu-baseline
.conda-env\python.exe -B scripts\profile_recorded_throughput.py cuda-baseline --overlay outputs\firewatch-ort132\candidate_local
.conda-env\python.exe -B scripts\profile_recorded_throughput.py cuda-optimized --overlay outputs\firewatch-ort132\candidate_local --compact --opencv-threads 4 --no-batch
.conda-env\python.exe -B scripts\profile_recorded_throughput.py cuda-paced --overlay outputs\firewatch-ort132\candidate_local --compact --opencv-threads 4 --paced --no-batch
.conda-env\python.exe -B scripts\profile_recorded_throughput.py cuda-batched-short --overlay outputs\firewatch-ort132\candidate_local --compact --opencv-threads 4 --limit 600
.conda-env\python.exe -B scripts\profile_recorded_throughput.py cuda-batched-full --overlay outputs\firewatch-ort132\candidate_local --compact --opencv-threads 4
.conda-env\python.exe -B scripts\profile_recorded_throughput.py cuda-batched-paced --overlay outputs\firewatch-ort132\candidate_local --compact --opencv-threads 4 --paced
```

Machine-readable stage distributions, resource samples, detector outputs and CUDA node placement are written under `outputs/firewatch-throughput/`.

## Saved results

| Replay | Decisions | Wall time | Throughput | Poll requests | Assessments |
|---|---:|---:|---:|---:|---:|
| CPU baseline | 5,564 | 529.731 s | 0.350370× | 5,565 | 186 |
| CUDA baseline | 5,564 | 474.543 s | 0.391118× | 5,565 | 186 |
| Optimized CUDA, unbatched | 5,564 | 263.113 s | 0.705409× | 5,565 | 186 |
| Optimized CUDA, unbatched paced | 5,564 | 320.257 s | 0.579542× | 5,707 | 186 |
| Batched CUDA, short | 600 | 16.152 s | 1.237435× | 204 | 20 |
| Batched CUDA, full | 5,564 | 220.705 s | 0.840650× | 2,497 | 186 |
| Batched CUDA, paced | 5,564 | 245.752 s | 0.754970× | 3,424 | 186 |

The batched-paced evidence lag was **57.130 s P95**, measured on 3,157 observable response ticks. The unbatched paced run observed 5,564 response ticks and reported **124.862 s P95**. The lag samples are response-level and differ in coverage. The batched full runs recorded 185.5355 s at the last nonterminal response. The unbatched runs recorded 185.6022 s. The saved terminal decision counts all match. The harness now uses the terminal timestamp for the full span when EOF shares a response with final batched decisions. The table retains the original measured ratios.

Every full run recorded 371 successful FireWatch, 927 person YOLO, 928 thermal, 370 YAMNet and 181 AST executions. CUDA profiles each recorded 239 CUDA node events. The saved FireWatch outputs match exactly at all 371 frame indices and timestamps across CUDA baseline, optimized, and full and paced batched configurations. The CPU full run lacks per-frame output, so full CPU/GPU detection parity cannot be established. The earlier isolated benchmark found smoke and empty-frame parity on identical inputs. None of the logged CUDA results contains an accepted fire-class detection. Positive fire-class parity remains open.

For batched unpaced replay, source advancement occupied 159.11 s. Sensor health accounted for 34.98 s including 28.85 s in fingerprint and freeze checks. Video decoding accounted for 22.64 s, person YOLO 14.56 s, AST 14.29 s and FireWatch 8.99 s. At the serial request boundary, poll RTT totaled 211.71 s and assessments 8.98 s. HTTP JSON and socket writes totaled 1.40 s. CUDA baseline responses totaled 938.23 MB compared with 2.36 MB batched, in decimal units. These figures capture the combined optimization suite and run variance. They do not isolate the effect of batching or thread tuning.

Peak process RAM was about 2.48 GiB in both batched full runs. Device-wide VRAM peaked at 2.44 GiB unpaced and 2.46 GiB paced. Median process thread counts were 113 and 112 and sampled GPU utilization was 4% median in both. These samples establish resource usage. They do not establish CPU thread contention or GPU operator occupancy.

Final verification passed 670 Python tests, including four new batching regressions, and 18 frontend tests. TypeScript, the production build, `pip check` and `git diff --check` also passed. Performance figures above come from the preserved runs preceding the final assessment-boundary safeguard.

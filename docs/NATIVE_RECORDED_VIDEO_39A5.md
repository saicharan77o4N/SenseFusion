# Step 39A.5 — Native recorded video

Build the React client with `npm.cmd --prefix dashboard/frontend run build`, then start the server with `.\.conda-env\python.exe -m dashboard.server`. Open `http://127.0.0.1:8765/`, select **Recorded fire perception**, and start the mission.

- **Native raw preview** uses two muted browser video elements and the original local MP4 files. The browser drives presentation at the selected speed independently of AI tick publication. Source frames are streamed as recorded. Unpaced AI runs use 1× preview speed.
- **Synchronized evidence (JPEG)** shows footage tied to the latest processed decision. It keeps the existing blackout, stale, unavailable, cached and recovery handling and 5 FPS cap. The raw preview always shows original footage and explicitly labels that distinction. Switch to JPEG mode to inspect injected sensor states.
- The native preview follows mission pause, resume, restart and stop. A paused single-step repositions both players to the processed decision. It binds to the runtime clock, so a restart discards both previous media elements. The preview opens once the recorded mission provides alignment metadata. Cold model initialization still affects mission startup.
- The on-screen metrics distinguish raw RGB video time, processed mission time, signed video lead over processing, estimated player timeline error and browser-reported presented FPS. Raw footage can advance past the processed clock. Assessments remain tied to that processed clock.

## Timing and transport

The recorded acquisition offset maps thermal source time to RGB mission time. The preview starts within the shared timeline. RGB leads and thermal corrects drift more gently within 300 ms. The deadband is 60 ms, rate correction is at most 5%, and large-drift seeks have a 1.5 s cooldown. A buffering or seeking camera pauses the pair until both have data. The offset and timeline error describe estimated replay alignment. Capture synchronization and spatial registration remain unverified.

The loopback server exposes two fixed links under `/api/recording/fire/`. They resolve through the configured fire mission and reject user-supplied paths and cross-origin requests. GET supports one closed, open-ended or suffix byte range, and HEAD reports length. Media GET streams bounded chunks on separate request threads, with four active recording transfers allowed. Status, commands, JPEG encoding and assessment still use a single mission owner. Native mode leaves JPEG encoding disabled.

## Browser verification

Start with **Native raw preview** at 1×. In browser developer tools, filter network requests for `/api/recording/` and verify that Range requests return 206 with `Content-Range`. Check that both FPS readouts settle near the recording cadence on a capable browser, and watch timeline error during continuous playback and after changing speed. Video lead may grow while inference is slower than real time. Pause and single-step, then resume, restart and stop. Switch to **Synchronized evidence (JPEG)** and verify the evidence frames remain bound to the processed tick. Check fullscreen for both native recordings.

## Recorded playback measurements

Run `.\.conda-env\python.exe -B scripts/evaluate_recorded_video.py --ticks 75` to reproduce the comparison. After a warm-up, both modes processed the same 75 decisions and three due assessments over 2.469 seconds of recorded mission time. Native transfer used concurrent byte ranges sized from each recording’s average bytes per second over that nominal span. The JPEG pass fetched each new evidence JPEG. The transfers exercise the same HTTP server and mission owner. They approximate the media workload and do not measure browser presentation.

| Measurement | Native range mode | JPEG evidence mode |
|---|---:|---:|
| Analysis wall time / throughput | 5.873 s / 0.420× | 6.252 s / 0.395× |
| Poll median / P95 | 46.129 / 430.302 ms | 41.006 / 419.898 ms |
| Media requests / bytes | 2 / 14,040,560 | 36 / 2,087,726 |
| Media request median / P95 | 25.661 / 34.956 ms | 2.087 / 21.594 ms |
| JPEG resize and encoding median / P95 | — | 3.260 / 6.810 ms |

Both files report a native rate of 29.970 FPS. The runtime applied a −150 ms thermal offset. Across the 75 paired source observations, the absolute residual after the offset was 16.533 ms P95. This measures source pairing on the estimated playback timeline. Browser-presented FPS and live player alignment remain unmeasured because the browser automation host was unavailable. A separate warmed run had a slower native inference pass, so this comparison does not establish a throughput gain for AI.

### Step 39A.6 profiling baseline

FireWatch uses OpenCV DNN on CPU. Its six successful invocations per pass took 388–391 ms median and 417–438 ms P95, and source-pipeline P95 tracked the same spikes. The stage timings below overlap and should not be added together.

| Measured stage | Native P95 | JPEG P95 |
|---|---:|---:|
| Runtime JSON validation and detachment, per call | 3.774 ms | 3.769 ms |
| Playback status and snapshot copy, per call | 2.996 ms | 2.714 ms |
| HTTP browser-value projection, per call | 1.617 ms | 1.714 ms |
| Rescue tracker snapshot, per call | 1.060 ms | 0.535 ms |
| Full assessment, three per run | 34.391 ms | 14.253 ms |

The RTX 5050 Laptop GPU reported device-wide utilization of 14% median in both passes. This includes other system activity and does not identify model compute or browser decode. The benchmark runs analysis unpaced, so it measures service and queue costs without intentional pacing waits. Synchronous inference still occupies the mission owner when it runs. Native media uses separate streaming handlers and can continue during that work.

# Step 39A — Recorded camera footage

From the repository root, build the React frontend and start the dashboard.

```powershell
npm.cmd --prefix dashboard/frontend run build
.\.conda-env\python.exe -m dashboard.server
```

Open `http://127.0.0.1:8765/`, select **Recorded fire perception**, and start playback. The RGB and thermal panels support fullscreen viewing. The classic console is still available at `/classic`. The other missions have no camera footage in the console.

## Publication and display

The dashboard's recorded fire adapter takes references to RGB and thermal frames already decoded and processed by the existing pipeline, including the acquisition failure transformations. Video remains outside mission telemetry. The source holds the last member of each equal-time group and a separate lookahead. The controller keeps staged and published frame references separate and promotes the staged frames with their associated telemetry. Restart and terminal transitions release those references.

The React client opts into camera metadata with `X-SenseFusion-Cameras: 1`. The response binds both feeds to mission ID, clock ID and published decision timestamp. Each image has its own sensor ID, frame index, content revision, original and display dimensions, and original and offset-adjusted timestamps. Original video time is estimated from the video index and FPS. Nanoseconds are rounded conversions of the original source seconds. Capture synchronization remains unverified.

- **Current** is from the published observation. **Cached** is a retained JPEG from the same run, sensor and content revision while the next eligible image waits for the rate limit. Cached metadata follows the retained image.
- **Stale** withholds age-expired or explicitly frozen frames. **Unavailable** withholds missing or invalid frames, or footage that cannot yet be encoded. **Blackout** indicates an explicitly injected blackout and withholds the image.
- The cache holds the latest JPEG and at most one superseded JPEG per camera, each limited to 512 KiB. The superseded token can complete a queued request for up to 500 ms, subject to the same sensor, revision, clock and mission-age checks. Images use the configured bounding box and preserve aspect ratio without upscaling. The default bounds are 640 × 480 at quality 75 and up to 5 FPS per camera. Use `--camera-width`, `--camera-height`, `--camera-quality`, and `--camera-fps` to configure them. The maximum rate is 5 FPS.
- The client fetches JPEGs from `/api/camera/rgb?frame=<token>` and `/api/camera/thermal?frame=<token>`. Opaque tokens identify cached bytes only while their publication is eligible. The endpoints check loopback Host and reject cross-origin requests. There are no request-supplied media paths. Camera status and image fetches do not advance the mission.
- The browser retains the last compatible decoded image in one slot while the other slot downloads and decodes its replacement. It shows retained footage and its own metadata as Cached. Updates coalesce while a request is in flight. Invalidated and late responses cannot restore cleared footage. The browser uses native image URLs and needs no object URLs.
- If a paused or single-step response is rate-limited, the serialized client schedules a read-only status refresh. It cancels the refresh for queued operator work and updates only the published decision. A failed image load hides the artwork. Incompatible camera metadata and terminal snapshots clear the feeds.

## Recorded API smoke and timing

Two sequential unpaced, 75-tick passes replayed the same opening 2.469 mission seconds through the production HTTP server. The second pass requested camera metadata and fetched each new JPEG. Measurements include polling and JPEG retrieval, with startup excluded. Encoder timing covers resize and JPEG compression. The runs had different startup and warm-up conditions, so the playback speed difference does not isolate the incremental cost of media.

| Measurement | Result |
|---|---:|
| Without cameras, wall time / achieved playback / poll P95 | 7.253 s / 0.340× / 402.120 ms |
| With cameras, wall time / achieved playback / poll P95 | 6.646 s / 0.372× / 428.984 ms |
| Resize and encode, 41 images, median / P95 / maximum | 3.835 / 6.928 / 9.023 ms |
| RGB, 21 images, median / maximum bytes | 58,147 / 58,432 |
| Thermal, 20 images, median / maximum bytes | 57,398 / 60,602 |

RGB was resized from 1920 × 1080 to 640 × 360. Thermal was resized from 640 × 512 to 600 × 480. The smoke decoded both JPEG streams and checked dimensions and publication identity. It also verified pause, single-step, speed change, resume, fresh restart clocks, old-token rejection and stop. Interactive browser rendering and fullscreen behavior were outside this API smoke.

Encoding shares the single-owner HTTP path with inference and playback. Step 42 should profile longer paired warm runs, command latency, image delivery and rendering under load. Detection overlays follow in Step 39B.

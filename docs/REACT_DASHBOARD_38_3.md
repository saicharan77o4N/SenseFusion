# Step 38.3 — React mission console

From the project root on Windows, build the frontend and launch the existing loopback server.

```powershell
npm.cmd --prefix dashboard/frontend ci
npm.cmd --prefix dashboard/frontend run build
.\.conda-env\python.exe -m dashboard.server
```

Open `http://127.0.0.1:8765/` for React and `http://127.0.0.1:8765/classic` for the independent vanilla console. Without a build, the root URL serves the vanilla console. Use one console tab per server. Both consoles control the same runtime, and closing a tab stops its polling rather than stopping the mission. Stop the server with Ctrl+C.

The npm manifest and lock pin React and React DOM 19.3.1, TypeScript 6.0.3, Vite 8.4.1, the Vite React plugin 6.3.1, Tailwind CSS and its Vite plugin 4.3.5, and Lucide React 1.87.0. Project-local Node 24 tooling runs the TypeScript tests with built-in type stripping. The delivered bundle is static and needs no Node process or CDN at runtime.

## API and lifecycle

- The client validates the catalog and versioned playback and assessment envelopes. It consumes the published status metadata and leaves mission-specific evidence payloads for subsequent panels. Decimal nanoseconds remain strings, with BigInt used for display and polling delays. Delays are rounded up to whole milliseconds and use a 5 ms minimum.
- One module-level session owns the queue and timers across React mounts. One operator action can queue behind in-flight automatic work. The operator action runs before the next automatic poll or assessment. When the last subscriber leaves, the session cancels its timer and lets the in-flight request settle.
- Assessments match the current mission, clock, published timestamp and assessment revision, with live evidence and no pending return control. A fresh mission clock clears the previous report. A failed command drops queued work and reconciles with a read-only status request. After an uncertain outcome or reconnect, the operator explicitly continues polling an already running mission. The 30-second client request deadline does not cancel backend work.
- The existing HTTP server strips queries before GET routing and serves the built index and allowlisted JS and CSS asset names. Commands still require the exact loopback Host, same-origin Origin and custom header. The server rejects traversal paths and asset resolutions outside the build’s asset directory.

## Validation and scope

`npm.cmd --prefix dashboard/frontend test` passed six frontend tests. The TypeScript check and production build passed. The Python suite passed 648 tests, including two new static-routing regressions. Dependency and whitespace checks passed.

A production HTTP smoke test used the typed client against the actual simulator. It exercised the query-string homepage, compiled assets, classic HTML, mission catalog, start, poll, pause, single-step, assessment, speed change, resume, restart with a fresh clock, and stop. Interactive verification of the React rendering was blocked by the browser integration. The classic start, pause, resume and stop flow had previously passed manual browser verification.

Sensor health, fusion, incidents, navigation and the 3D viewport have labeled reserved sections. This step keeps the single-operator synchronous backend. Sustained latency, payload size and multi-tab ownership remain review items, alongside the existing navigation and route-validation limitations.

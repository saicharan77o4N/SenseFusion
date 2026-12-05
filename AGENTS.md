# SenseFusion engineering guide

- Read `docs/ARCHITECTURE.md`, `docs/PROGRESS.md`, `docs/ISSUE_REGISTER.md`, `docs/SETUP.md`, the active step notes and recent Git history before resuming. Verify the working tree and preserve local changes and historical results.
- SenseFusion is a local fire-and-rescue replay and simulation prototype. Recorded fire and handheld navigation missions are independent. Simulation truth belongs to sensor generation, evaluation and explicitly labeled reference views. Estimates may use only causal sensor evidence.
- Keep coordinate frame, physical origin, mission clock and continuity segment explicit. Abstain when evidence is unavailable. Keep route validation independent of scenario truth and provisional risk indicators separate from flight clearance.
- Keep the runtime single-owner. Project published decisions only, preserve integer nanoseconds in Python and decimal strings in browser JSON, and bound telemetry and media. Preserve classic, CPU, and optional CUDA paths.
- Run `.conda-env\python.exe -B -m unittest discover -s tests -q`, `.conda-env\python.exe -m pip check`, `npm.cmd --prefix dashboard\frontend test`, `npm.cmd --prefix dashboard\frontend run build` and `git diff --check`. The build includes TypeScript. Use local package locks and existing datasets.
- Record completed milestones and verified measurements in the active step notes and progress log. Keep issue IDs and acceptance history. Commit or push only when requested.
- The Step 40 checkpoint, comparison commands and evidence boundaries are in `docs/SPATIAL_INTELLIGENCE_40.md`. The dashboard demo uses the dense profile. Use `--simulation-navigation-profile baseline` to compare before changing estimator settings.
- For paused assessment regressions, run `.conda-env\python.exe -B scripts\evaluate_spatial_dashboard_40.py --paused-assessment`. The simulator waits before acquisition using its exact delivery schedule. Never assess staged data as the published tick or carry clearance across a timestamp or revision change.

- Step 41 fault controls are scoped to one mission clock and one operator revision. Keep requested policy, published policy, scheduled failure and sensor recovery distinct. Apply overrides before perception or navigation, preserve already acquired decisions and keep incident grouping in the dashboard.
- Run `.conda-env\python.exe -B scripts\evaluate_interactive_failures_41.py` for the loopback fault scenarios and no-override comparison against `cbdca69`. The four deferred Step 40 manual navigation checks remain Step 44 work.

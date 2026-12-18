# Local demonstration dashboard

This package extends the existing secure-sidecar-monitor repository. It contains no credentials.
Run the commands from the repository root with its Python virtual environment active.

1. Extract the archive into the repository (do not overwrite existing files).
2. Run `python dashboard/install_dashboard.py`. The installer verifies exact matches
   before editing monitor/alert_delivery.py, monitor/Dockerfile and .gitignore.
3. Run `python -m pytest -q tests/unit`.
4. Run `& .\start-dashboard.ps1`. No new dashboard directory is mounted.
5. Open http://127.0.0.1:8500. Email starts OFF. Use the switch to enable configured SMTP.
6. Trigger a simulated failure. Check the real structured alert and its SMTP acceptance status.

The monitor remains outbound-only. The Windows-host dashboard is a separate demo tool,
binds to loopback, uses fixed operation arguments and protects state-changing requests
with an origin check and session token. Never expose it to a network.

The host-side SQLite history retains up to 500 alerts plus 500 fixed action/recovery events;
the displayed timeline retains the latest 500 combined entries. It polls the last 600
timestamped monitor log lines every 3 seconds. It stores only validated structured alerts,
recognized delivery states and fixed local action/recovery labels; not raw log content.
Log entries removed or rotated before the dashboard observes them cannot be reconstructed.

Email settings are stored in /tmp/dashboard-control.json inside the monitor container.
The local dashboard uses a fixed Docker exec command as the existing non-root user.
No new host directory is shared. Each launch recreates the monitor, so email starts off.
SMTP credentials remain in the existing secrets file.
Disabling email prevents new queue submissions and pending attempts while disabled.
A message already being sent may still complete. SMTP acceptance does not guarantee inbox
delivery. The SMS toggle is disabled until a real SMS provider is configured.

The basic launch enables only previously demonstrated HTTP simulations and container restart.
Advanced controls require the verified existing crash-test, host-oom-test and
container-oom-test Compose overrides. Do not launch -Advanced until they have been reviewed.
The controlled container OOM checks Docker's effective 64 MiB memory and swap limits before
starting its allocator, and attempts to restore the normal configuration in a finally block.
Never perform a real host or GPU OOM test on the computer.

On graceful shutdown (Ctrl+C), the dashboard attempts to disable its email switch.
If shutdown is interrupted or Docker is unavailable, the switch may remain on until the
monitor is stopped or recreated. To stop the containers
as well, run docker compose stop from the project directory.

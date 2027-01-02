# Shell and Navigation

> The shell of the desktop app. The Streamlit shell (`app.py`, `app_pages/`) was removed on 2026-12-28 (ADR-035).

## 1. Parts

| Part | File | What it does |
|---|---|---|
| Launcher | `launcher.py` | Single instance, data folder, ports, the window (pywebview), the sync API child, the daily jobs |
| Server | `server/desktop/app.py` | Serves the built pages and the routes under `/api/web/v1`, only on `127.0.0.1` |
| Pages | `desktop_ui/src/app/App.tsx` | Session check, sidebar, routes. `navItems` lists the pages in order |
| Daily jobs | `services/daily_jobs.py` | Every hour: local and GitHub backup, exchange rates, alert emails, milestones, training of a new category model (first a minute after the start, because it slows the pages). Each job checks for itself if it is due |

Pages: Home `/`, Activity `/activity`, Income `/income`, Import `/import`, Plan `/plan`, Travel `/travel`,
Wealth `/wealth`, Insights `/insights`, Ask `/ask`, Rewards `/rewards`, Dashboards `/dashboards`,
Household `/household`, Settings `/settings`, Audit log `/audit-log`.

## 2. Start

```text
launcher.py main()
  _prepare_state()            data folder: EXPENSE_TRACKER_DATA_DIR, else `data/` (source) or %LOCALAPPDATA%\ExpenseTracker (installed)
  _run_desktop()
    _acquire_instance_guard   a second start brings the open window to the front
    _start_sync_api           child process, port 8502, HTTPS
    _desktop_application      FastAPI app with a secret for this start, on a free loopback port
    _wait_for_health          both servers must answer before the window opens
    daily_jobs.start          background thread
    webview window            closing it stops the child and the server
```

`launcher.py --smoke` checks a build without opening a window, `--ocr-smoke` checks the receipt reader.
`--work-smoke FOLDER` works with the files that `tools/package_check.py` makes, for the check of the Windows package.
`run_server.bat` and `run_server.ps1` check the Python environment, build the pages when they are older than
their source (`tools/build_desktop_ui.py`), and call `launcher.py`.

## 3. Rules

1. The page server listens only on `127.0.0.1`. Another device uses the phone app and the sync API, never the pages.
2. Every route that reads user data needs the session cookie; every route that writes also needs the CSRF token (`server/desktop/sessions.py`).
3. A slow or failing job (mail, GitHub, prices, rates) must not block the window or stop the other jobs.
4. Stop only the processes that the launcher started.

## 4. Common tasks

| Task | Where |
|---|---|
| Add a page | `navItems` and the route in `App.tsx`, a page file, a route file in `server/desktop/`, a command in `services/` |
| Add a daily job | `services/daily_jobs.py`, with its own check if it is due |
| Add an environment variable | the module that reads it, and the Configuration table of the root `README.md` |

Tests: `tests/test_native_launcher.py`, `tests/test_launcher_runtime.py`, `tests/test_launcher_smoke.py`,
`tests/test_windows_launchers.py`, `desktop_ui/src/app/App.test.tsx`, `desktop_ui/e2e/`.

*Last verified on 2026-12-28, after the removal of the Streamlit app (NJO-19).*

# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

TeamOn is a Windows-only system-tray utility that keeps the machine looking active (Teams/Slack presence) by repositioning the mouse cursor one pixel every 60 seconds, using an *absolute* `SendInput` move. Two source files: `team_on.py` (app) and `test_team_on.py` (tests).

## Commands

```powershell
pip install -r requirements.txt
python -m unittest test_team_on            # all tests
python -m unittest test_team_on.KeepActiveControllerTests.test_toggle_switches_between_enabled_and_disabled   # single test
python team_on.py                          # run the tray app
python -m PyInstaller TeamOn.spec          # build dist/TeamOn.exe (windowed, no console)
```

No linter or formatter is configured.

**Build with `python -m PyInstaller`, never the bare `pyinstaller` command.** This machine has two interpreters: Python 3.10.11 (pyenv) has `pystray`, `PIL` and the pinned PyInstaller 6.21.0, while `pyinstaller.exe` on `PATH` belongs to a separate Python 3.13 install that has neither. Building with the `PATH` one succeeds silently and produces an exe that dies on startup with `ModuleNotFoundError: No module named 'pystray'`. Sanity check: a correct build is ~14 MB; the broken one is ~28 MB (it bundles numpy from the other environment). The exe is locked while the tray app runs — stop it before rebuilding.

## Architecture

Three layers, deliberately separated so the testable logic never touches Win32 or the tray:

1. **Win32 layer** — module-level `ctypes` bindings to `user32`/`kernel32`/`advapi32` (`_get_cursor_position`, `_get_virtual_horizontal_bounds`, `_get_virtual_desktop_rect`, `_send_absolute_mouse_move` via `SendInput`, `_get_foreground_window_description` for the failure diagnostic, plus the pure `_normalize_to_virtual_desktop` helper). The only code that talks to Windows.
2. **Logic layer** — `PersistentMousePulse` and `KeepActiveController`. Both take their collaborators as constructor callables, so tests inject fakes. No imports of `pystray`/`PIL` at this level.
3. **UI layer** — `TeamOnApp` wires layers 1 and 2 into a `pystray` icon and owns all logging/icon-color decisions. `pystray` and `PIL` are imported *inside* functions/`__init__`, not at module top, so `import team_on` works in a test/headless context.

Consequence: **new behavior belongs in the logic layer with injected dependencies**, not in `TeamOnApp`. Adding a top-level `import pystray` would break the whole test suite.

### PersistentMousePulse

Each call moves the cursor 1px horizontally and *leaves it there* — the displacement is what Windows counts as activity; snapping back would undo it. Direction alternates every call (`self._direction`), so the cursor oscillates around its position instead of drifting. It clamps against the **virtual** screen bounds (multi-monitor aware) and reverses inward at either edge.

Three load-bearing details, all learned from bugs where the cursor silently never moved for an entire session:

- **The move must be absolute.** A relative `MOUSEEVENTF_MOVE` delta is a *mickey*, not a pixel: Windows scales it by the pointer speed/acceleration curve, so `dx=1` rounds down to **zero pixels** on any machine with a raised `MouseSensitivity` — `SendInput` still returns success. `_send_absolute_mouse_move` sends `MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK` with normalized 0–65535 coordinates, which bypasses that transform entirely. `VIRTUALDESK` is required: without it the range maps to the primary monitor only, so the cursor would jump off a secondary display. Never "simplify" this back to a relative move.
- **The pulse verifies displacement.** If `after == before` it raises `OSError`, which routes through the existing `on_pulse_error` path (orange icon, logged, stays enabled, retries). Nothing else in the pipeline can detect a move that was accepted but had no effect. Expect this to fire on a locked workstation (Win+L), the UAC secure desktop, or a disconnected RDP session — presence is lost in those cases regardless, and the error makes it visible instead of silent.
- **The app must run elevated.** UIPI (User Interface Privilege Isolation) discards input injected by a medium-integrity process for as long as an *elevated* window owns the foreground, and `SendInput` still returns success — so a user working in an admin terminal got a permanently orange icon and went idle in Teams. `TeamOn.spec` sets `uac_admin=True` (a `requireAdministrator` manifest) and `BuildSpecTests` guards that line; running `python team_on.py` unelevated reproduces the symptom. The trade-off is a UAC prompt at launch, and autostart via the Startup folder no longer works — Windows will not auto-elevate, so autostart needs a Task Scheduler entry with "run with highest privileges".

### KeepActiveController

Owns a daemon worker thread started in `__init__` and coordinates via a single `threading.Condition`:

- Enabling fires a pulse **immediately**, then waits `interval_seconds` between pulses.
- `_activation_id` increments on each enable so a disable→enable during the interval wait breaks out and pulses at once rather than finishing the stale sleep.
- A raised pulse exception is reported through `on_pulse_error` and the controller **stays enabled** and retries next interval — never self-disable on a failed pulse.
- After `stop()`, `enable()`/`toggle()` are no-ops (`_stopping`).
- Callbacks (`on_state_change`, `on_pulse_error`, `on_pulse_success`) are invoked **outside** the lock; keep them non-blocking and don't call back into the controller from them.

### Tray status

Icon color is state: grey = disabled, green = enabled, orange = enabled but last pulse failed. `_pulse_has_error` tracks the transition so recovery is logged once.

### Logging

`create_diagnostic_logger` writes a rotating log to `%LOCALAPPDATA%\TeamOn\teamon.log` (256 KB × 3). The logger name is keyed on the resolved path and `propagate=False`, so tests can point it at a temp file without duplicate handlers.

Every `Pulse failed` line carries `foreground=<image> pid=<n> elevated=<bool>` — the one fact that separates a UIPI block (`elevated=True`) from a locked workstation, and the reason the UIPI bug took a whole session to find. `_get_foreground_window_description` opens the process with `PROCESS_QUERY_INFORMATION` and falls back to `PROCESS_QUERY_LIMITED_INFORMATION`, because `OpenProcessToken` needs the former while only the latter is granted across integrity levels; `elevated=denied` is the honest answer for a hardened target (a Chrome renderer, say). The lookup is wrapped in `try/except` at the call site: a diagnostic must never swallow the error report that turns the icon orange.

## Testing notes

Tests are `unittest`, no external test deps, and drive real threads with short `interval_seconds` (0.02) plus `threading.Event`/deadline polling — never bare sleeps for synchronization.

`send_move` fakes take **absolute** `(x, y)` and must set the fake cursor to that target (`cursor_x = x`), never `cursor_x += dx`. The old relative fakes are exactly why the suite stayed green while the real cursor never moved: the double modelled the broken assumption (1 mickey == 1 pixel) instead of the contract. Always `self.addCleanup(controller.stop)` when constructing a controller; the thread is a daemon but an unstopped one leaks across tests. `TrayStatusTests` builds a `TeamOnApp` via `__new__` and stubs the attributes it needs, bypassing `__init__` so no tray or Win32 call happens.

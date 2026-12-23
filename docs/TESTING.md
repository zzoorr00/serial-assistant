# Testing scope

Version **1.9.3**, tested with Python 3.12.4 on Windows 10 x64.

The application name is `FreeBCI Serial Assistant`. Title and heading checks verify
the English name and current version. Runtime and GUI language checks include the application
name with no exceptions. The supplied monitor and USB icon must load from `assets/app.ico`.

## Unit and stream checks

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*.py' -v
```

50 tests cover encoding, HEX validation, binary loopback, recording/export, reconnect and
cancellation, no replay of stale commands, timeouts and bounded queues; stream formatting,
split UTF-8, CR/LF/CRLF, line breaks on direction changes and all 71 HEX widths from 20 to 90; live baud changes
on the same handle, driver rejection rollback, native USB CDC 0-baud readback (open, transfer, baud switch, rollback and reconnect), bounded post-scan initial open retry and reconnect at the last applied rate; identity
protocol validation, read-only probing and scan exclusions; English runtime messages, localized
OS-error fallback and baud validation. A fake serial stream repeatedly announces another baud
and sends invalid bytes; the host rate stays fixed until explicitly changed.

Channel validation covers dynamic acquisition capabilities such as `[4]`, `[8,16]` and `[24]`,
each supported active count, rejection of empty/duplicate/nonpositive/noninteger capabilities
and active counts outside the list, recovery at the next valid packet, unchanged receiver rules,
and fragmented 4-channel replies during baud trials.

Rate tests cover elapsed-time calculation, refresh intervals, idle zero, counter resets and
display units. Recording tests cover application version, initial and late-start context,
device metadata, live baud changes and rejection, open/write errors, reconnect, multiline
error escaping, and recording-only RX/TX totals including queue overflow.

## Windows GUI simulations

```powershell
.\.venv\Scripts\python.exe tests\smoke_gui.py
.\.venv\Scripts\python.exe tests\smoke_features.py
.\.venv\Scripts\python.exe tests\smoke_search_rates.py
```

The tests temporarily open windows and use loopback or simulated ports, never real device ports.
They check text/HEX rendering, direction colors, sent-byte visibility, row-width rerendering, actual monospace glyph widths and first-byte
pixel alignment; timestamps, pause/clear, exports, recording, independent windows, reconnect and
cancel, and the final in-flight read during close. An 8 MiB simulated stream is compared byte for
byte with its raw recording, while checking display/cache bounds and GUI heartbeat gaps.

Feature simulations check opening at the selected 921600 baud, switching by selecting a preset,
committing custom input on Enter or Tab, restoring the confirmed rate on a driver mismatch,
identity names/IDs/busy markers, no
automatic rate changes, manual sends, English labels/tooltips/device descriptions/error fallbacks,
non-native English recording dialogs, connected-port scan exclusion, scan cancellation, auto-canceling active scans on Open port (including transient post-scan busy retry and Cancel open) and orderly
shutdown. Demo COM names and IDs are synthetic. Results and screenshots are in `test-output/`.

Dynamic identity simulations scan `[4]`, `[8,16]` with either active count, and `[24,32]`;
both port names and the device label show capabilities, with the active count in hover details.

Search/rate simulations check literal forward/backward/wrapped search, case matching, Unicode
positions, original direction colors, keyboard shortcuts, HEX display search, hidden sent bytes,
clear/rebuild behavior, real loopback rates while display is paused, idle zero and unchanged counters
after cache clearing. They verify continued recording during search and orderly close with a footer.
Screenshots at 1180x840 and the minimum 1000x700 layout are in `test-output/search_rates_*.png`.

## Remaining hardware checks

Connect a real device, verify COM/settings and text/HEX send/receive. Change the board baud
externally and select the same rate here; verify traffic resumes without closing the port.
Scan compatible idle acquisition boards and receivers and check their identity. Record for 10–30
minutes, toggle views and pause/resume, restart the board and reconnect USB at the same COM number.
Confirm recording continues, Close stops reconnect attempts, and raw files match expected traffic.

Software simulations do not establish actual driver compatibility or device-side data integrity.
Real USB rate changes, native USB CDC 0-baud readback, scan-to-open handoff on real COM drivers, identity responses, power cycles, sustained traffic and another PC are
separate hardware checks.

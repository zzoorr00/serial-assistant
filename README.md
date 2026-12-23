# FreeBCI Serial Assistant

**Source version 1.9.3** · Windows x64 · Python 3.12 · PyQt5 · pySerial

Monitor serial traffic, search the display and record sessions with separate RX and TX files.
To use 1.9.3, [run from source](#start-from-source) or [build a Windows executable](#test-and-build).
The [1.8.1 Windows download](https://github.com/zzoorr00/serial-assistant/releases/tag/v1.8.1) is an older version.

![FreeBCI Serial Assistant 1.9.3 with a simulated device and HEX data](docs/images/serial-assistant.png)

## Features

- Select or enter a COM port; configure baud rate, data bits, parity and stop bits.
- Select a baud rate to use it immediately on the open port.
- Explicit FreeBCI identity scan: board/receiver name, chip, device ID and busy-port status.
- Text and HEX send/receive; UTF-8, GB18030, ASCII and Latin-1 encoding.
- Streaming text preserves CRLF/LF/CR and split UTF-8 characters across reads.
- Aligned monospace HEX rows with **20–90 bytes per row** (default 32).
- Sent bytes are red and received bytes are green in the receive pane.
- Optional millisecond timestamps, pause display, clear cache and independent windows.
- Automatic reconnect to the same COM port after a successful initial connection.
- Background recording and cache export with bounded display memory.
- Live RX/TX rates alongside byte totals, with no extra status panel.
- Compact display search with previous/next, case matching and keyboard shortcuts.
- Recording context, connection events and recording-only byte totals.

## Start from source

Use Python 3.12 x64 (tested with 3.12.4). Run in this folder:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

In VS Code, open this folder, select `.venv\Scripts\python.exe`, then run `main.py`.
Runtime files are `main.py`, `serial_core.py`, `display_format.py`, `device_identity.py`,
`device_scan.py`, `ui_text.py` and `assets/app.ico`. No other project is required.

## Use

1. Plug in a device. Startup only lists ports. Click **Scan devices** to query supported
   FreeBCI interfaces, then select a COM port. Unknown devices can still be selected manually.
2. Select a baud rate (default 115200, 8N1), then click **Open port**. Opening uses the value in the field.
3. While connected, select another preset to switch immediately. For a custom rate, finish typing
   and press Enter or leave the field. The connection status shows the confirmed host baud rate.
4. Enter text and click **Send** or press Ctrl+Enter. For HEX send, use `01 03 00 00 FF`,
   without `0x` prefixes or commas. **Append ending** adds CRLF/LF/CR in either send mode.
5. Enable **HEX view** and set **Per row** to 20–90. Each pair such as `AF` counts as one byte;
   spaces and timestamps are excluded. Changes reformat the cached data.
   Clear **Show sent bytes** to hide sent data from the receive pane, including cached
   entries. Recording and cache export still include both directions in timestamped logs.
6. For a complete session, click **Start recording...** before opening the port. Choose a
   parent folder, then wait for **Saved** after stopping. Closing the window also finishes files.

Click **+ New window**, for independent connections and settings.
A COM port is normally exclusive: close its connection in other software before opening it here.
Select `loop:// - Software loopback (no device)` to test without hardware.

The application controls, tooltips and status messages are English. Received/sent data is
preserved in its original encoding. User-selected filesystem names are not renamed.

## Rates and display search

The bottom status line shows cumulative RX/TX byte counts and rates in B/s, KiB/s or MiB/s
(1 KiB = 1024 bytes). Rates update about every 0.5 seconds from counter changes over actual
monotonic elapsed time. They return to zero during idle periods; pause, search and Clear cache
do not stop receiving or reset totals. Hover over the statistics for exact cache and eviction counts.
TX counts bytes accepted by the serial write API, not an acknowledgement from the device.

Use the search field above received data, or **Ctrl+F**. **Enter / F3 / Next** finds the next
match; **Shift+F3 / Previous** finds the previous one, wrapping at the ends. **Match case**
is optional. **Esc** in the search field, or its clear button, clears the query and highlight.
Finding a match turns off **Auto scroll** so new traffic does not pull the display away;
enable Auto scroll again to follow incoming data. Receiving and recording continue.

Search is literal and applies to the currently displayed text, including visible sent bytes.
In HEX view, enter spaced values such as `A0 01 FF`. Matches stay within a displayed line;
search does not interpret a binary protocol, cross HEX row boundaries, or search hidden, evicted
or not-yet-rendered data. New traffic marks the search status as **Data updated**; use Next or
Previous to search again. The entire display is not rescanned on every incoming block.

## Manual baud changes and reconnect

There is no automatic baud detection or switching. Incoming baud announcements and invalid
data never change the active port's baud rate. If another program changes the board's baud,
select the matching value here. Other serial settings require closing first.

The worker configures the existing handle. On Windows COM ports it queries the driver after
open, reconnect and each change. Native USB CDC ports that accept configuration and report
`0` baud open normally and are marked in the status bar and recording log. If the driver
rejects a change or reports a different non-zero rate, the window shows the reason and the
verified previous setting. If opening or restoring a rate cannot be verified, the port closes. Reconnect uses the last confirmed rate. Pending
sends are cancelled during changes and in-flight bytes can span settings. The board's own
configuration is independent of the host port.

After the first successful open, a silent or restarting board does not cause the handle to close.
If USB disappears or the driver reports a disconnect, the monitor retries the same COM port every
0.5 seconds, keeping the settings and recorder. Click **Close port** to stop retrying. A new COM
number must be selected manually. Pending commands are not replayed after reconnect. Unresolved
open errors and write timeouts require a manual reopen; timed-out writes may have sent some bytes.

## FreeBCI identity scan

**Scan devices** queries compatible acquisition boards and BLE receivers, showing their names,
COM numbers and IDs. Hover for chip, firmware and address details. Click again to cancel.
The active connection in any window, occupied ports and unknown USB interfaces are skipped.

Acquisition names show the reported `supported_channels`, for example `4 channels` or
`8/16 channels`; hover details show the current `active_channels` separately. Supported channels
must be a nonempty list of distinct positive integers, and the active count must be an integer
in that list. Channel counts are not restricted to a fixed set. BLE receivers retain an empty
supported list and an active count of zero.

The scanner uses the existing `freebci.identity` v1 protocol: a read-only `0x1D` query on known
Espressif USB `303A:1001` and CH343 `1A86:55D3` interfaces. An explicit scan tries 115200,
921600 and 2000000 on temporary idle-port handles, up to about 3.6 seconds per device.
This does not change a connected monitor's settings. Binary streams stop the query for that port.
Scanning briefly opens and reads idle ports. Clicking **Open port** during a scan cancels active
scans and waits for the scanner to release its handles. If the selected port is still busy just
after an identity scan, opening retries briefly. Click **Cancel open** to stop waiting.
DTR/RTS are set low before opening, though drivers may still produce a transient on open.

## Recording and export

Recording creates a unique `Serial_date_time_process` subfolder containing:

- `session.log`: UTF-8 timestamped HEX records, direction, byte counts and session context.
- `rx.bin`: all received bytes in order, including incorrectly decoded bytes at mismatched baud rates.
- `tx.bin`: bytes accepted by the serial write API; this does not confirm receipt by the device.

Recording starts when requested and cannot recover earlier data. It continues across port closes
and reopens until stopped. Files flush about every 0.5 seconds. Normal completion ends the log
with `STOP: recording closed normally`; recording errors may leave incomplete files.

The header records the application version and start time with timezone offset. A `CONTEXT`
entry records connection state, COM port, baud, data bits, parity, stop bits, DTR/RTS and flow-control
settings. If the selected device was previously identified, its reported identity and firmware
are included; recording does not issue extra identity queries.

Connection requests, successful opens/reconnects, disconnections, open/write errors, baud changes
and rejected baud changes are recorded as comment lines. A recording started after opening the
port captures the current configuration. Normal completion (and a drained queue-overflow stop)
adds an end time, duration and `SUMMARY` with **bytes written during this recording**, excluding
earlier traffic. The terminal STOP/INCOMPLETE line describes recording completion, not whether
the connection remained uninterrupted. A disk failure can prevent writing the footer; check the
recording error shown in the application. Raw files retain the original bytes.

**Export cache...** saves only the recent cache (up to 1 MiB / 8192 blocks), as a timestamped HEX
`.log` or received-only raw `.bin`. It is independent of the current display mode. The screen is
limited to 4000 lines and about one million characters. Text lines without terminators wrap at
about 4096 characters for responsiveness; raw files remain unchanged. Read blocks and display
rows are byte-stream fragments, not protocol packet boundaries.

**Pause display** affects only rendering. Receiving, counters and recording continue. **Clear cache**
does not delete recorded files or reset total RX/TX counts. The display queue is limited to 1 MiB /
8192 blocks and reports skipped bytes. The independent recording queue is limited to 32 MiB /
65536 blocks; overflow stops recording with an error. These bounds cannot prevent losses in the
device, driver or operating system.

## Test and build

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*.py' -v
.\.venv\Scripts\python.exe tests\smoke_gui.py
.\.venv\Scripts\python.exe tests\smoke_features.py
.\.venv\Scripts\python.exe tests\smoke_search_rates.py
powershell -ExecutionPolicy Bypass -File tools\build.ps1
```

Build output: `dist\FreeBCI Serial Assistant.exe`, a standalone Windows x64 executable; Python is not required
to run it. Build and simulation output stays in local folders. Test scripts temporarily
open GUI windows and use software loopback or fake devices. See [testing scope](docs/TESTING.md).

`SOURCE_MANIFEST.json` lists the SHA256 checksum of every tracked file except the manifest itself.
Manual DTR/RTS controls and hardware flow control are unavailable.

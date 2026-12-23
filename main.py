"""FreeBCI serial debugging assistant: bounded GUI with background serial/disk IO."""
from __future__ import annotations

from collections import deque
from dataclasses import asdict
from datetime import datetime
import os
from pathlib import Path
import queue
import sys
import threading

import PyQt5
from PyQt5.QtCore import QCoreApplication, QLocale, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QIcon, QTextCharFormat, QTextCursor, QTextDocument
from PyQt5.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QMainWindow, QPlainTextEdit, QPushButton,
    QSpinBox, QSplitter, QTextEdit, QVBoxLayout, QWidget,
)

from serial_core import DisplayBuffer, RateMeter, SerialSession, encode_send, export_records, format_rate
from display_format import StreamFormatter
from serial_core import validate_baud
from ui_text import APP_NAME, VERSION, english_text, error_text
from device_scan import scan_ports


APP_ICON = Path(__file__).resolve().parent / "assets" / "app.ico"
HISTORY_BYTES = 1024 * 1024

# Qt 5's wheel can encode its built-in plugin path incorrectly in Chinese
# directories. Supplying the real Unicode path also makes source launches work.
_plugin_path = Path(PyQt5.__file__).resolve().parent / "Qt5" / "plugins"
if _plugin_path.is_dir():
    QCoreApplication.addLibraryPath(str(_plugin_path))


def combo(values, current=None, editable=False):
    widget = QComboBox()
    widget.addItems(values)
    widget.setEditable(editable)
    if current:
        widget.setCurrentText(current)
    return widget


class MonitorWindow(QMainWindow):
    windows = set()

    def __init__(self):
        super().__init__()
        self.windows.add(self)
        self.session = SerialSession()
        self.rate_meter = RateMeter()
        self.ui_events = queue.SimpleQueue()
        self.history = deque()
        self.history_bytes = 0
        self.render_queue = DisplayBuffer()
        self.history_trimmed = 0
        self.screen_dropped = 0
        self.connected = False
        self.connecting = False
        self.closing = False
        self.port_scan = False
        self.scan_identify = False
        self.scan_stop = threading.Event()
        self.identities = {}
        self.active_port = ""
        self.pending_open = None
        self.baud_pending = False
        self.exporting = False
        self.recording = False
        self.log_pending = False
        self.log_path = ""
        self._build_ui()
        self._reset_decoders()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(40)
        self.refresh_ports(identify=False)

    def _build_ui(self):
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(str(APP_ICON)))
        self.resize(1180, 840)
        self.setMinimumSize(1000, 700)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(12)
        heading = QHBoxLayout()
        title = QLabel(APP_NAME)
        title.setObjectName("title")
        heading.addWidget(title)
        subtitle = QLabel(f"SERIAL MONITOR  /  {VERSION.upper()}")
        subtitle.setObjectName("muted")
        heading.addWidget(subtitle)
        heading.addStretch()
        self.new_window = QPushButton("+ New window")
        self.new_window.clicked.connect(self.open_window)
        heading.addWidget(self.new_window)
        layout.addLayout(heading)

        config_frame = QFrame()
        config_frame.setObjectName("card")
        grid = QGridLayout(config_frame)
        grid.setContentsMargins(14, 12, 14, 12)
        self.port = combo([], editable=True)
        self.port.setMinimumWidth(225)
        self.port.setToolTip("Select or type a COM port; loop:// is a software loopback test")
        self.refresh = QPushButton("Scan devices")
        self.refresh.setToolTip("Query supported FreeBCI USB devices. Busy ports and unknown interfaces are skipped. Click again to cancel.")
        self.refresh.clicked.connect(lambda: self.refresh_ports(identify=True))
        self.baud = combo(["1200", "2400", "4800", "9600", "19200", "38400", "57600", "115200", "230400", "460800", "921600", "1000000", "2000000"], "115200", True)
        self.baud.setToolTip("Open at the selected baud rate. While connected, select a rate or finish typing with Enter or Tab. The status shows the confirmed host setting.")
        self.baud.setInsertPolicy(QComboBox.NoInsert)
        self.baud.setCompleter(None)
        self.baud.activated.connect(self.commit_baudrate)
        self.baud.lineEdit().editingFinished.connect(self.commit_baudrate)
        self.baud_label = QLabel("Baud rate (next open)")
        self.baud.lineEdit().textEdited.connect(
            lambda: self.baud_label.setText("Baud rate (editing)") if self.connected else None)
        self.bits = combo(["5", "6", "7", "8"], "8")
        self.parity = combo(["N None", "E Even", "O Odd", "M Mark", "S Space"])
        self.stopbits = combo(["1", "1.5", "2"])
        self.open_button = QPushButton("Open port")
        self.open_button.setObjectName("primary")
        self.open_button.setMinimumWidth(115)
        self.open_button.clicked.connect(self.toggle_port)
        labels = ["Port / device", "", "Baud rate", "Data bits", "Parity", "Stop bits", ""]
        controls = [self.port, self.refresh, self.baud, self.bits, self.parity, self.stopbits, self.open_button]
        for col, (label, control) in enumerate(zip(labels, controls)):
            grid.addWidget(self.baud_label if control is self.baud else QLabel(label), 0, col)
            grid.addWidget(control, 1, col)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(2, 1)
        layout.addWidget(config_frame)
        self.config_controls = [self.port, self.bits, self.parity, self.stopbits]

        self.identity_label = QLabel("Device identity: click Scan devices to query; startup only lists ports")
        self.identity_label.setTextFormat(Qt.PlainText)
        self.identity_label.setWordWrap(True)
        self.identity_label.setObjectName("muted")
        layout.addWidget(self.identity_label)
        self.port.currentTextChanged.connect(self.update_identity_label)

        display_bar = QHBoxLayout()
        self.hex_view = QCheckBox("HEX view")
        self.hex_columns = QSpinBox()
        self.hex_columns.setRange(20, 90)
        self.hex_columns.setValue(32)
        self.hex_columns.setSuffix(" bytes")
        self.hex_columns.setKeyboardTracking(False)
        self.hex_columns.setToolTip("20-90 bytes per HEX row, default 32. Spaces and timestamps are excluded.")
        self.hex_columns.setEnabled(False)
        self.hex_view.toggled.connect(self.hex_columns.setEnabled)
        self.timestamps = QCheckBox("Timestamps")
        self.timestamps.setChecked(True)
        self.show_sent = QCheckBox("Show sent bytes")
        self.show_sent.setChecked(True)
        self.show_sent.setToolTip("Show sent bytes in red. This setting only affects the display.")
        self.autoscroll = QCheckBox("Auto scroll")
        self.autoscroll.setChecked(True)
        self.encoding = combo(["UTF-8", "GB18030", "ASCII", "Latin-1"])
        self.pause = QPushButton("Pause display")
        self.pause.setCheckable(True)
        self.pause.toggled.connect(self.pause_display)
        self.clear = QPushButton("Clear cache")
        self.clear.clicked.connect(self.clear_history)
        for widget in [self.hex_view, QLabel("Per row"), self.hex_columns, self.timestamps, self.show_sent,
                       self.autoscroll, QLabel("Encoding"), self.encoding]:
            display_bar.addWidget(widget)
        display_bar.addStretch()
        display_bar.addWidget(self.pause)
        display_bar.addWidget(self.clear)
        layout.addLayout(display_bar)
        for control in [self.hex_view, self.timestamps, self.show_sent]:
            control.toggled.connect(self.rebuild_display)
        self.encoding.currentTextChanged.connect(self.rebuild_display)
        self.hex_columns.valueChanged.connect(self.rebuild_display)

        splitter = QSplitter(Qt.Vertical)
        self.receive = QPlainTextEdit()
        self.receive.setReadOnly(True)
        self.receive.setPlaceholderText("Received and sent data appears here.\nSelect a port and baud rate, then click Open port.\nUse loop:// to test without a device.")
        data_font = QFont("Consolas", 10)
        data_font.setStyleHint(QFont.Monospace)
        data_font.setFixedPitch(True)
        self.receive.setFont(data_font)
        self.receive.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.receive.document().setMaximumBlockCount(4000)
        receive_panel = QWidget()
        receive_layout = QVBoxLayout(receive_panel)
        receive_layout.setContentsMargins(0, 0, 0, 0)
        receive_layout.setSpacing(7)
        search_bar = QHBoxLayout()
        search_bar.setSpacing(7)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Find in displayed data...  Ctrl+F")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMaxLength(256)
        self.search_edit.setToolTip("Literal search in the current display, including visible sent bytes. In HEX view, enter spaced bytes such as A0 01. Searches stay within a displayed line; hidden and evicted data is excluded.")
        self.search_case = QCheckBox("Match case")
        self.search_previous = QPushButton("Previous")
        self.search_previous.setToolTip("Previous match (Shift+F3)")
        self.search_next = QPushButton("Next")
        self.search_next.setToolTip("Next match (Enter / F3)")
        self.search_status = QLabel("Displayed data")
        self.search_status.setObjectName("muted")
        self.search_status.setMinimumWidth(100)
        search_bar.addWidget(self.search_edit, 1)
        for widget in (self.search_case, self.search_previous, self.search_next, self.search_status):
            search_bar.addWidget(widget)
        receive_layout.addLayout(search_bar)
        receive_layout.addWidget(self.receive, 1)
        splitter.addWidget(receive_panel)
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(180)
        self.search_timer.timeout.connect(lambda: self.find_received(restart=True))
        self.search_edit.textChanged.connect(self.search_changed)
        self.search_case.toggled.connect(self.search_changed)
        self.search_edit.returnPressed.connect(self.find_received)
        self.search_previous.clicked.connect(lambda: self.find_received(backward=True))
        self.search_next.clicked.connect(lambda: self.find_received())
        self.receive.textChanged.connect(self.search_display_changed)
        self.search_previous.setEnabled(False)
        self.search_next.setEnabled(False)
        send_panel = QWidget()
        send_layout = QVBoxLayout(send_panel)
        send_layout.setContentsMargins(0, 7, 0, 0)
        send_bar = QHBoxLayout()
        send_bar.addWidget(QLabel("Send data"))
        self.hex_send = QCheckBox("HEX send")
        self.hex_send.setToolTip("Example: 01 03 00 00 FF. No 0x prefixes, commas or odd hex digits.")
        send_bar.addWidget(self.hex_send)
        send_bar.addStretch()
        send_bar.addWidget(QLabel("Append ending"))
        self.ending = combo(["None", "CRLF (\\r\\n)", "LF (\\n)", "CR (\\r)"])
        send_bar.addWidget(self.ending)
        self.send_button = QPushButton("Send  Ctrl+Enter")
        self.send_button.setObjectName("primary")
        self.send_button.setEnabled(False)
        self.send_button.clicked.connect(self.send_data)
        send_bar.addWidget(self.send_button)
        send_layout.addLayout(send_bar)
        self.send_edit = QPlainTextEdit()
        self.send_edit.setPlaceholderText("Text or hex data, for example: Hello or 01 03 00 FF")
        self.send_edit.setFont(data_font)
        self.send_edit.setMaximumHeight(150)
        self.send_edit.setMinimumHeight(70)
        send_layout.addWidget(self.send_edit)
        splitter.addWidget(send_panel)
        splitter.setSizes([400, 130])
        layout.addWidget(splitter, 1)
        from PyQt5.QtWidgets import QShortcut
        from PyQt5.QtGui import QKeySequence
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.send_data)
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=self.send_data)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.focus_search)
        QShortcut(QKeySequence("F3"), self, activated=self.find_received)
        QShortcut(QKeySequence("Shift+F3"), self, activated=lambda: self.find_received(backward=True))
        clear_search = QShortcut(QKeySequence("Escape"), self.search_edit, activated=self.search_edit.clear)
        clear_search.setContext(Qt.WidgetShortcut)

        save_bar = QHBoxLayout()
        self.export_button = QPushButton("Export cache...")
        self.export_button.setToolTip("Export up to 1 MiB of recent cached data. Start recording for a complete session.")
        self.export_button.clicked.connect(self.export_history)
        self.record_button = QPushButton("Start recording...")
        self.record_button.setToolTip("Save timestamped HEX logs and raw RX/TX bytes. Pause and Clear affect the display only.")
        self.record_button.clicked.connect(self.toggle_recording)
        self.log_label = QLabel("For a complete session, start recording before opening the port")
        self.log_label.setObjectName("muted")
        self.log_label.setWordWrap(True)
        save_bar.addWidget(self.export_button)
        save_bar.addWidget(self.record_button)
        save_bar.addWidget(self.log_label, 1)
        layout.addLayout(save_bar)
        self.status = QLabel("● Disconnected")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.stats = QLabel("RX 0 B  ·  TX 0 B")
        self.stats.setObjectName("muted")
        self.stats.setWordWrap(True)
        layout.addWidget(self.stats)
        self.setStyleSheet("""
            QMainWindow, QWidget { background: #f5f7fb; color: #23344c; font-family: 'Segoe UI'; font-size: 13px; }
            QLabel#title { font-size: 25px; font-weight: 700; }
            QLabel#muted { color: #65758a; font-size: 12px; }
            QFrame#card { background: #ffffff; border: 1px solid #dce3ed; border-radius: 9px; }
            QFrame#card QLabel { background: #ffffff; color: #65758a; font-size: 12px; }
            QPushButton { background: #ffffff; border: 1px solid #ced8e5; padding: 7px 12px; border-radius: 5px; }
            QPushButton:hover { background: #eaf0f9; }
            QPushButton:checked { background: #e2ebf8; }
            QPushButton#primary { background: #2463d4; color: white; border-color: #2463d4; }
            QPushButton#primary:hover { background: #1b50b0; }
            QPushButton:disabled { background: #edf0f4; color: #95a1b1; border-color: #dce3ed; }
            QComboBox, QSpinBox, QLineEdit { background: white; border: 1px solid #ced8e5; border-radius: 4px; padding: 5px; min-height: 22px; }
            QComboBox:disabled, QSpinBox:disabled { background: #edf0f4; color: #7c8a9b; }
            QPlainTextEdit { background: white; border: 1px solid #ced8e5; border-radius: 6px; padding: 7px; selection-background-color: #c6dbff; font-family: 'Consolas'; font-size: 13px; }
            QCheckBox { spacing: 5px; }
            QCheckBox::indicator { width: 15px; height: 15px; }
        """)

    def open_window(self):
        child = MonitorWindow()
        child.show()

    def focus_search(self):
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    def search_changed(self, *_):
        self.search_timer.stop()
        self.receive.setExtraSelections([])
        enabled = bool(self.search_edit.text())
        self.search_previous.setEnabled(enabled)
        self.search_next.setEnabled(enabled)
        self.search_status.setText("Press Enter" if enabled else "Displayed data")
        if enabled:
            self.search_timer.start()
        else:
            cursor = self.receive.textCursor()
            cursor.clearSelection()
            self.receive.setTextCursor(cursor)

    def search_display_changed(self):
        # No full-document rescans on incoming traffic. Cursor selections follow
        # edits; discard a highlight if its data has been evicted or reformatted.
        if self.search_edit.text():
            self.search_status.setText("Data updated")
            for selection in self.receive.extraSelections():
                actual = selection.cursor.selectedText()
                query = self.search_edit.text()
                matches = actual == query if self.search_case.isChecked() else actual.casefold() == query.casefold()
                if not matches:
                    self.receive.setExtraSelections([])
                    break

    def find_received(self, backward=False, restart=False):
        self.search_timer.stop()
        query = self.search_edit.text()
        if not query:
            self.focus_search()
            return False
        flags = QTextDocument.FindFlags()
        if self.search_case.isChecked():
            flags |= QTextDocument.FindCaseSensitively
        if backward:
            flags |= QTextDocument.FindBackward
        document = self.receive.document()
        cursor = self.receive.textCursor()
        origin = (cursor.selectionStart() if backward else cursor.selectionEnd())
        if restart:
            origin = 0
        found = document.find(query, origin, flags)
        wrapped = False
        if found.isNull() and not restart:
            origin = document.characterCount() - 1 if backward else 0
            found = document.find(query, origin, flags)
            wrapped = not found.isNull()
        if found.isNull():
            self.receive.setExtraSelections([])
            self.search_status.setText("Not found")
            return False
        self.autoscroll.setChecked(False)
        self.receive.setTextCursor(found)
        self.receive.ensureCursorVisible()
        highlight = QTextEdit.ExtraSelection()
        highlight.cursor = found
        highlight.format.setBackground(QColor("#dbeafe"))
        self.receive.setExtraSelections([highlight])
        self.search_status.setText("Found (wrapped)" if wrapped else "Found")
        self.search_status.setToolTip("Auto scroll is off to keep the match visible. Enable Auto scroll to follow new data. Receiving and recording continue.")
        return True

    def refresh_ports(self, identify=True):
        if self.port_scan:
            self.scan_stop.set()
            self.refresh.setText("Canceling...")
            return
        if self.pending_open is not None:
            return
        self.port_scan = True
        self.scan_identify = identify
        self.scan_stop.clear()
        self.refresh.setText("Cancel scan")
        excluded = {w.active_port for w in self.windows if w.session.is_alive() or w.pending_open is not None}

        def scan():
            try:
                scan_ports(lambda kind, value: self.ui_events.put((kind, value)), self.scan_stop.is_set,
                           identify=identify, excluded=excluded)
            except Exception as exc:
                self.ui_events.put(("scan_error", error_text(exc)))
            finally:
                self.ui_events.put(("scan_done", ""))
        threading.Thread(target=scan, name="port-scan", daemon=True).start()

    def update_identity_label(self, *_):
        result = self.identities.get(self.selected_port())
        if result and result.identity:
            identity = result.identity
            self.identity_label.setText(f"Device: {identity.display_name}  ·  ID {identity.uid}  ·  Query baud {result.baudrate}")
            self.identity_label.setToolTip(identity.details)
        elif result:
            self.identity_label.setText("Device identity: " + english_text(result.message))
            self.identity_label.setToolTip(english_text(result.message))
        else:
            self.identity_label.setText("Device identity: not queried; click Scan devices")

    def commit_baudrate(self):
        if not self.connected or self.connecting or self.closing or self.baud_pending or self.session.stop_event.is_set():
            return
        try:
            rate = validate_baud(self.baud.currentText().strip())
            if rate == self.session.current_baud:
                self.baud.setCurrentText(str(rate))
                self.baud_label.setText("Baud rate")
                return
            self.session.set_baudrate(rate)
            self.baud_pending = True
            self.baud_label.setText("Baud rate (switching)")
            self.status.setStyleSheet("")
            self.status.setText(f"Switching to {rate} baud...")
            self.update_controls()
        except Exception as exc:
            self.baud.setCurrentText(str(self.session.current_baud))
            self.baud_label.setText("Baud rate")
            self.show_error(f"{error_text(exc)}. Current setting: {self.session.current_baud} baud.")

    def update_controls(self):
        closing_port = self.connected and self.session.stop_event.is_set()
        self.baud.setEnabled(not (self.closing or self.connecting or self.baud_pending or closing_port))
        self.send_button.setEnabled(self.connected and not (self.baud_pending or self.closing or closing_port))
        self.refresh.setEnabled(not self.closing and self.pending_open is None)

    def connected_status(self):
        self.status.setToolTip("")
        self.status.setStyleSheet("color: #14745e;")
        baud_text = f"{self.session.current_baud} baud"
        if self.session.baud_reported is False:
            baud_text += " (USB CDC; driver reports 0)"
            self.status.setToolTip(
                "The port accepted configuration and reports 0 baud. Native USB CDC ports transfer at USB speed without a physical UART baud rate."
            )
        self.status.setText(f"● Connected {self.active_port}  ·  {baud_text}  ·  {self.bits.currentText()}{self.parity.currentText()[0]}{self.stopbits.currentText()}")

    def selected_port(self):
        text = self.port.currentText().strip()
        index = self.port.currentIndex()
        if index >= 0 and text == self.port.itemText(index):
            return self.port.itemData(index)
        return text

    def toggle_port(self):
        if self.connected or self.connecting:
            if self.pending_open is not None:
                self.pending_open = None
                self.connecting = False
                self.baud_label.setText("Baud rate (next open)")
                self.open_button.setText("Open port")
                self.open_button.setEnabled(not self.closing)
                for control in self.config_controls:
                    control.setEnabled(not self.closing)
                self.status.setStyleSheet("")
                self.status.setText("● Port closed")
                self.update_controls()
                return
            self.session.close()
            self.status.setText("Closing port...")
            self.open_button.setEnabled(False)
            self.send_button.setEnabled(False)
            return
        try:
            port = self.selected_port()
            if not port:
                raise ValueError("Select or enter a serial port, for example COM3")
            baud = validate_baud(self.baud.currentText().strip())
        except Exception as exc:
            self.show_error(error_text(exc))
            return
        scan = self.identities.get(port)
        metadata = asdict(scan.identity) if scan and scan.identity else None
        config = dict(port=port, baudrate=baud, bytesize=int(self.bits.currentText()),
                      parity=self.parity.currentText()[0], stopbits=float(self.stopbits.currentText()))
        scanning = [w for w in self.windows if w.port_scan]
        if scanning:
            had_identify = any(w.scan_identify for w in scanning)
            for window in scanning:
                window.scan_stop.set()
                if window.scan_identify:
                    window.refresh.setText("Canceling...")
            self.pending_open = (config, metadata, had_identify)
            self.active_port = port
            self.connecting = True
            self.status.setStyleSheet("")
            self.status.setText(f"● Stopping scan, opening {port} at {baud} baud...")
            self.baud_label.setText("Baud rate (opening)")
            self.open_button.setText("Cancel open")
            for control in self.config_controls:
                control.setEnabled(False)
            self.update_controls()
            return
        self._begin_open(config, metadata, retry_initial_open=0)

    def _begin_open(self, config, metadata, retry_initial_open=0):
        try:
            self.session.open(config, device_metadata=metadata, retry_initial_open=retry_initial_open)
            self.active_port = config["port"]
        except Exception as exc:
            self.connecting = False
            self.baud_label.setText("Baud rate (next open)")
            self.open_button.setText("Open port")
            for control in self.config_controls:
                control.setEnabled(not self.closing)
            self.update_controls()
            self.show_error(error_text(exc))
            return
        self.connecting = True
        self.update_controls()
        self.status.setStyleSheet("")
        self.status.setText(f"● Opening {config['port']} at {config['baudrate']} baud…")
        self.baud_label.setText("Baud rate (opening)")
        self.open_button.setText("Cancel open")
        for control in self.config_controls:
            control.setEnabled(False)

    def _try_pending_open(self):
        if self.pending_open is None or self.closing:
            return
        if any(w.port_scan for w in self.windows):
            return
        config, metadata, had_identify = self.pending_open
        self.pending_open = None
        if metadata is None:
            scan = self.identities.get(config["port"])
            if scan and scan.identity:
                metadata = asdict(scan.identity)
        self._begin_open(config, metadata, retry_initial_open=5 if had_identify else 0)

    def send_data(self):
        if not self.connected or not self.send_button.isEnabled():
            return
        try:
            ending = ["", "\r\n", "\n", "\r"][self.ending.currentIndex()]
            data = encode_send(self.send_edit.toPlainText(), self.hex_send.isChecked(), self.encoding.currentText(), ending)
            self.session.send(data)
        except Exception as exc:
            self.show_error(f"Send failed: {error_text(exc)}")

    def _reset_decoders(self):
        self.formatter = StreamFormatter(self.encoding.currentText(), self.timestamps.isChecked(), self.hex_view.isChecked(),
                                         hex_bytes_per_line=self.hex_columns.value())

    def rebuild_display(self, *_):
        self.receive.clear()
        self.receive.setExtraSelections([])
        self.render_queue.clear()
        self._reset_decoders()
        if not self.pause.isChecked():
            for record in self.history:
                self.render_queue.put(record)

    def pause_display(self, paused):
        self.pause.setText("Resume display" if paused else "Pause display")
        self.render_queue.clear()
        if not paused:
            self.rebuild_display()

    def clear_history(self):
        self.history.clear()
        self.history_bytes = 0
        self.history_trimmed = 0
        self.screen_dropped = 0
        self.session.display.clear()
        self.rebuild_display()

    def render_record(self, record):
        return self.formatter.render(record)

    def append_render(self, records):
        if not records:
            return
        scrollbar = self.receive.verticalScrollBar()
        old_scroll = scrollbar.value()
        cursor = QTextCursor(self.receive.document())
        cursor.movePosition(QTextCursor.End)
        # Group runs by direction to reduce QTextDocument calls under load.
        group = []
        direction = None
        show_sent = self.show_sent.isChecked()
        for record in records:
            if not show_sent and record.direction == "TX":
                continue
            if direction is not None and record.direction != direction:
                self._insert_group(cursor, direction, group)
                group = []
            direction = record.direction
            group.append(self.render_record(record))
        self._insert_group(cursor, direction, group)
        document = self.receive.document()
        if document.characterCount() > HISTORY_BYTES + 1:
            trim = QTextCursor(document)
            trim.setPosition(document.characterCount() - HISTORY_BYTES - 1)
            trim.movePosition(QTextCursor.EndOfBlock)
            trim.movePosition(QTextCursor.NextCharacter)
            trim.setPosition(0, QTextCursor.KeepAnchor)
            trim.removeSelectedText()
        if self.autoscroll.isChecked():
            scrollbar.setValue(scrollbar.maximum())
        else:
            scrollbar.setValue(old_scroll)

    @staticmethod
    def _insert_group(cursor, direction, group):
        fmt = QTextCharFormat()
        fmt.setForeground(QColor("#14745e" if direction == "RX" else "#c62828"))
        cursor.insertText("".join(group), fmt)

    def toggle_recording(self):
        if self.recording:
            self.session.stop_recording()
            self.recording = False
            self.log_pending = True
            self.record_button.setEnabled(False)
            self.record_button.setText("Finishing recording...")
            return
        folder = QFileDialog.getExistingDirectory(self, "Select a recording folder (a session subfolder will be created)", options=QFileDialog.DontUseNativeDialog)
        if not folder:
            return
        self.start_recording_at(Path(folder))

    def start_recording_at(self, parent):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        directory = Path(parent) / f"Serial_{stamp}_{os.getpid()}"
        try:
            self.session.start_recording(directory)
        except Exception as exc:
            self.show_error(error_text(exc))
            return
        self.log_pending = True
        self.log_path = str(directory)
        self.record_button.setEnabled(False)
        self.record_button.setText("Creating recording...")

    def export_history(self):
        if not self.history:
            self.show_error("There is no cached data to export")
            return
        path, chosen = QFileDialog.getSaveFileName(self, "Export recent cache (up to 1 MiB; use recording for complete sessions)",
            f"SerialCache_{datetime.now():%Y%m%d_%H%M%S}.log", "Timestamped HEX log (*.log);;Raw received bytes (*.bin)", options=QFileDialog.DontUseNativeDialog)
        if path:
            self.export_to(path, "*.bin" in chosen)

    def export_to(self, path, raw=False):
        records = tuple(self.history)
        self.exporting = True
        self.export_button.setEnabled(False)

        def save():
            try:
                export_records(path, records, raw)
                self.ui_events.put(("exported", str(path)))
            except Exception as exc:
                self.ui_events.put(("export_error", error_text(exc)))
        threading.Thread(target=save, name="cache-export", daemon=True).start()

    def show_error(self, text):
        text = english_text(text, "Operation failed. Check the device, port, permissions and settings.")
        self.status.setText("● " + text)
        self.status.setStyleSheet("color: #b52937;")
        self.status.setToolTip(text)

    def handle_event(self, kind, detail):
        if kind == "opened":
            self.connected = True
            self.connecting = False
            self.open_button.setText("Close port")
            self.active_port = detail
            self.baud_pending = False
            self.baud.setCurrentText(str(self.session.current_baud))
            self.baud_label.setText("Baud rate")
            self.connected_status()
        elif kind == "closed":
            self.baud_label.setText("Baud rate (next open)")
            self.connected = self.connecting = False
            self.baud_pending = False
            self.send_button.setEnabled(False)
            self.open_button.setText("Open port")
            self.open_button.setEnabled(not self.closing)
            for control in self.config_controls:
                control.setEnabled(not self.closing)
            if "#b52937" not in self.status.styleSheet():
                self.status.setStyleSheet("")
                self.status.setText("● Port closed")
            else:
                self.show_error("Port closed. " + self.status.text().removeprefix("● "))
        elif kind == "baud_changed":
            self.baud_pending = False
            self.baud_label.setText("Baud rate")
            self.baud.setCurrentText(str(detail["baudrate"]))
            if self.connected:
                self.connected_status()
        elif kind == "baud_error":
            self.baud_pending = False
            self.baud_label.setText("Baud rate")
            self.baud.setCurrentText(str(self.session.current_baud))
            self.show_error(detail)
        elif kind == "reconnecting":
            self.connected = False
            self.connecting = True
            self.baud_pending = False
            self.baud_label.setText("Baud rate (retry)")
            self.baud.setCurrentText(str(self.session.current_baud))
            self.send_button.setEnabled(False)
            self.open_button.setText("Close port")
            self.status.setStyleSheet("color: #a26012;")
            detail = english_text(detail, "Device disconnected; waiting to reconnect")
            self.status.setText("● " + detail)
            self.status.setToolTip(detail)
        elif kind == "error":
            self.show_error(detail)
        elif kind == "log_started":
            detail = english_text(detail, "selected location")
            self.recording = True
            self.log_pending = False
            self.record_button.setEnabled(not self.closing)
            self.record_button.setText("Stop recording")
            self.log_label.setText("Recording: " + detail)
            self.log_label.setToolTip(detail)
        elif kind in ("log_stopped", "log_error"):
            detail = english_text(detail, "selected location")
            self.recording = self.log_pending = False
            self.session.stop_recording()
            self.record_button.setEnabled(not self.closing)
            self.record_button.setText("Start recording...")
            self.log_label.setText(("Recording error: " if kind == "log_error" else "Saved: ") + detail)
            self.log_label.setToolTip(detail)
            if kind == "log_error":
                self.show_error(detail)
        elif kind in ("ports", "scan_error"):
            if kind == "scan_error":
                self.show_error("Port scan failed: " + detail)
                return
            old = self.selected_port()
            self.identities = {}
            self.port.clear()
            for name, description in detail:
                self.port.addItem(f"{name} - {english_text(description, 'Serial device')}", name)
            self.port.addItem("loop:// - Software loopback (no device)", "loop://")
            match = self.port.findData(old)
            if match >= 0:
                self.port.setCurrentIndex(match)
            elif old:
                self.port.setEditText(old)
        elif kind == "identity":
            self.identities[detail.device] = detail
            index = self.port.findData(detail.device)
            if index >= 0:
                label = f"{detail.device} — {detail.identity.display_name}" if detail.identity else self.port.itemText(index)
                if detail.occupied:
                    label += " [Busy]"
                self.port.setItemText(index, label)
                self.port.setItemData(index, detail.identity.details if detail.identity else english_text(detail.message), Qt.ToolTipRole)
            self.update_identity_label()
        elif kind == "scan_done":
            self.port_scan = False
            self.scan_identify = False
            self.refresh.setText("Scan devices")
        elif kind in ("exported", "export_error"):
            detail = english_text(detail, "selected location")
            self.exporting = False
            self.export_button.setEnabled(not self.closing)
            if kind == "export_error":
                self.show_error("Export failed: " + detail)
            else:
                self.log_label.setText("Cache exported: " + detail)
                self.log_label.setToolTip(detail)

    def poll(self):
        for source in (self.session.events, self.ui_events):
            for _ in range(50):
                try:
                    kind, detail = source.get_nowait()
                except queue.Empty:
                    break
                self.handle_event(kind, detail)
        self._try_pending_open()
        self.update_controls()
        records, dropped = self.session.display.drain(65536, 256)
        self.screen_dropped += dropped
        if dropped:
            self._reset_decoders()
        for record in records:
            self.history.append(record)
            self.history_bytes += len(record.data)
            while self.history_bytes > HISTORY_BYTES or len(self.history) > 8192:
                oldest = self.history.popleft()
                self.history_bytes -= len(oldest.data)
                self.history_trimmed += len(oldest.data)
            if not self.pause.isChecked():
                self.render_queue.put(record)
        if not self.pause.isChecked():
            render, skipped = self.render_queue.drain(32768, 128)
            self.screen_dropped += skipped
            if skipped:
                self._reset_decoders()
            self.append_render(render)
        rx, tx = self.session.counters()
        rx_rate, tx_rate = self.rate_meter.update(rx, tx)
        extra = f"  ·  Display skipped {self.screen_dropped:,} B (recording is separate)" if self.screen_dropped else ""
        self.stats.setText(f"RX {rx:,} B  ({format_rate(rx_rate)})  ·  TX {tx:,} B  ({format_rate(tx_rate)})"
                           f"  ·  Cache {self.history_bytes / 1024:.0f} / 1,024 KiB" + extra)
        self.stats.setToolTip(f"Rates use received/written bytes over actual elapsed time, updated every 0.5 s."
                             f"\nPause, search and Clear cache do not reset totals or rates."
                             f"\nCache {self.history_bytes:,} B; evicted {self.history_trimmed:,} B."
                             f"\nDisplay skipped {self.screen_dropped:,} B. Recording is independent.")
        if self.closing and not self.session.is_alive():
            # Keep the recorder attached until the final in-flight read returns.
            self.session.stop_recording()
        if self.closing and not self.session.busy() and not self.exporting and not self.port_scan:
            self.close()

    def closeEvent(self, event):
        if not self.closing:
            self.closing = True
            self.pending_open = None
            self.scan_stop.set()
            self.session.close()
            if not self.session.is_alive():
                self.session.stop_recording()
            self.connected = self.connecting = False
            for widget in [*self.config_controls, self.baud, self.refresh, self.open_button, self.send_button, self.record_button, self.export_button, self.new_window]:
                widget.setEnabled(False)
        if self.session.busy() or self.exporting or self.port_scan:
            event.ignore()
            self.status.setText("● Closing the connection and finishing files. Please wait...")
            return
        self.timer.stop()
        self.search_timer.stop()
        self.windows.discard(self)
        event.accept()


def main():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    QLocale.setDefault(QLocale(QLocale.English, QLocale.UnitedStates))
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(QIcon(str(APP_ICON)))
    app.setStyle("Fusion")
    window = MonitorWindow()
    window.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())

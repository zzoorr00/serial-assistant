"""GUI integration of online baud changes, English UI and identity scanning."""
import faulthandler
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "windows")
faulthandler.dump_traceback_later(25, repeat=True)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QLabel, QPushButton, QCheckBox, QComboBox, QPlainTextEdit, QFileDialog
from main import APP_ICON, APP_NAME, VERSION, MonitorWindow
from device_identity import IDENTITY_PREFIX, parse_identity
from device_scan import ScanResult
from ui_text import english_text
import re

app = QApplication([])
app.setQuitOnLastWindowClosed(False)
app.setStyle("Fusion")
output = Path(__file__).resolve().parents[1] / "test-output"
output.mkdir(exist_ok=True)
results = {}


def select_preset(combo, rate):
    QApplication.setActiveWindow(combo.window())
    combo.setFocus()
    wait_for(combo.hasFocus)
    combo.showPopup()
    view = combo.view()
    item = combo.model().index(combo.findText(rate), 0)
    assert item.isValid()
    # Wait for native popup layout and the initial mouse-release guard before scrolling.
    wait_for(view.isVisible)
    QTest.qWait(QApplication.doubleClickInterval() + 50)
    view.scrollTo(item)
    wait_for(lambda: view.viewport().rect().contains(view.visualRect(item).center()))
    QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.visualRect(item).center())


def wait_for(predicate, timeout=6):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if predicate(): return
        QTest.qWait(5)
    raise AssertionError("GUI feature wait timed out")


value = dict(protocol="freebci.identity", version=1, chip="C5", role="eeg_acquisition",
             uid="AABBCCDDEEFF", address="", supported_channels=[8, 16], active_channels=16,
             firmware="demo-identity1", transport="usb_uart_ch343")
identity = parse_identity(IDENTITY_PREFIX + json.dumps(value).encode("ascii") + b"\n")
hold_scan = [False]
scan_started = threading.Event()
scan_calls = []


def scanner(notify, cancelled, identify=False, excluded=()):
    scan_calls.append((identify, excluded))
    notify("ports", [("COM51", "模拟采集板"), ("COM52", "模拟占用端口")])
    if identify:
        scan_started.set()
        while hold_scan[0] and not cancelled(): time.sleep(0.003)
        if cancelled(): return
        notify("identity", ScanResult("COM51", occupied=True, message="Connected in this window") if "COM51" in excluded
               else ScanResult("COM51", identity, False, 115200))
        notify("identity", ScanResult("COM52", occupied=True, message="Port busy"))


target = [115200]
opened, writes = [], []
class Port:
    in_waiting = 12
    def __init__(self, baud): self._baud = baud
    @property
    def baudrate(self): return self._baud
    @baudrate.setter
    def baudrate(self, rate):
        self._baud = 57600 if rate == 123456 else rate
    def open(self): opened.append(self)
    def read(self, size):
        time.sleep(0.008)
        return b"waiting...\r\n" if self.baudrate == target[0] else b"\xff\x80\x00bad\n"
    def write(self, data): writes.append((self.baudrate, data)); return len(data)
    def close(self): pass


with patch("main.scan_ports", scanner), tempfile.TemporaryDirectory() as temp:
    window = MonitorWindow()
    window.show()
    assert APP_NAME == "FreeBCI Serial Assistant"
    assert APP_ICON.is_file() and not window.windowIcon().isNull()
    results["usb_eeg_window_icon_loaded"] = True
    assert window.windowTitle() == APP_NAME
    assert "debug" not in window.windowTitle().lower()
    assert any(label.text() == APP_NAME for label in window.findChildren(QLabel))
    assert any(label.text() == f"SERIAL MONITOR  /  {VERSION.upper()}" for label in window.findChildren(QLabel))
    results["application_title_and_heading"] = True
    wait_for(lambda: not window.port_scan)
    assert scan_calls == [(False, set())], scan_calls
    QTest.mouseClick(window.refresh, Qt.LeftButton)
    wait_for(lambda: not window.port_scan)
    assert window.selected_port() == "COM51"
    assert "C5" in window.port.currentText()
    assert "AABBCCDDEEFF" in window.identity_label.text()
    assert "Busy" in window.port.itemText(window.port.findData("COM52"))
    results["identity_rows_keep_com_and_show_name_id_occupied"] = True

    for channels, active in (([4], 4), ([8, 16], 8), ([8, 16], 16), ([24, 32], 24)):
        value.update(supported_channels=channels, active_channels=active)
        identity = parse_identity(IDENTITY_PREFIX + json.dumps(value).encode("ascii") + b"\n")
        assert identity is not None
        QTest.mouseClick(window.refresh, Qt.LeftButton)
        wait_for(lambda: not window.port_scan)
        capability = f"({'/'.join(map(str, channels))} channels)"
        assert capability in window.port.currentText(), window.port.currentText()
        assert capability in window.identity_label.text(), window.identity_label.text()
        assert f"\nActive channels: {active}\n" in window.identity_label.toolTip()
        assert f"\nActive channels: {active}\n" in window.port.itemData(window.port.currentIndex(), Qt.ToolTipRole)
    results["dynamic_channel_capabilities_and_active_state_in_scan_ui"] = True

    window.session.factory = lambda *a, **k: Port(k["baudrate"])
    with patch.object(QFileDialog, "getExistingDirectory", return_value=temp) as folder_dialog:
        window.toggle_recording()
        assert folder_dialog.call_args.kwargs["options"] & QFileDialog.DontUseNativeDialog
    wait_for(lambda: window.recording)
    writer = window.session.writers[-1]
    window.baud.setCurrentText("921600")
    QTest.mouseClick(window.open_button, Qt.LeftButton)
    wait_for(lambda: window.connected)
    assert window.baud.isEnabled() and opened[0].baudrate == 921600
    assert window.baud.currentText() == "921600" and "921600 baud" in window.status.text()
    assert not any(button.text() == "Apply" for button in window.findChildren(QPushButton))
    assert not window.bits.isEnabled()
    target[0] = 921600
    results["opened_at_selected_921600"] = True

    # Incoming rate announcements never change the host baud automatically.
    target[0] = 2000000
    QTest.qWait(120)
    assert window.session.current_baud == 921600
    assert len(opened) == 1 and writes == []
    target[0] = 921600
    window.clear_history()
    window.hex_view.setChecked(True)
    window.hex_columns.setValue(20)
    wait_for(lambda: bool(window.receive.toPlainText()))
    window.log_label.setText("Recording: simulated session (sample data)")
    def assert_english_ui():
        cjk = re.compile(r"[\u3400-\u9fff]")
        strings = [window.windowTitle()]
        for widget_type in (QLabel, QPushButton, QCheckBox):
            for widget in window.findChildren(widget_type):
                strings.extend([widget.text(), widget.toolTip()])
        for widget in window.findChildren(QComboBox):
            strings.extend(widget.itemText(i) for i in range(widget.count()))
            strings.append(widget.toolTip())
        for widget in window.findChildren(QPlainTextEdit):
            strings.append(widget.placeholderText())
        assert not any(cjk.search(text) for text in strings), [text for text in strings if cjk.search(text)]
    assert_english_ui()
    window.show_error("设备无法访问")
    assert_english_ui()
    window.connected_status()
    results["english_labels_tooltips_descriptions_and_error_fallback"] = True
    window.grab().save(str(output / "gui_features.png"))
    results["no_automatic_baud_changes"] = True

    window.send_edit.setPlainText("v")
    QTest.mouseClick(window.send_button, Qt.LeftButton)
    wait_for(lambda: bool(writes))
    assert writes == [(921600, b"v")]
    target[0] = 115200
    select_preset(window.baud, "115200")
    wait_for(lambda: window.session.current_baud == 115200 and not window.baud_pending)
    assert len(opened) == 1
    assert "115200 baud" in window.status.text()
    edit = window.baud.lineEdit()
    for text, key in (("345678", Qt.Key_Return), ("765432", Qt.Key_Tab), ("bad", Qt.Key_Return)):
        previous = opened[0].baudrate
        QApplication.setActiveWindow(window)
        window.baud.setFocus()
        wait_for(edit.hasFocus)
        edit.selectAll()
        QTest.keyClicks(edit, text)
        QTest.qWait(70)
        assert opened[0].baudrate == previous
        QTest.keyClick(edit, key)
        expected = previous if text == "bad" else int(text)
        wait_for(lambda: window.baud.currentText() == str(expected) and
                 opened[0].baudrate == expected and not window.baud_pending)
        assert f"{expected} baud" in window.status.text()
    assert len(opened) == 1
    results["preset_enter_tab_and_invalid_input_on_same_handle"] = True
    window.baud.setFocus()
    edit.selectAll()
    QTest.keyClicks(edit, "123456")
    QTest.keyClick(edit, Qt.Key_Return)
    wait_for(lambda: not window.baud_pending and "reports 57600" in window.status.text())
    assert opened[0].baudrate == 765432 and window.baud.currentText() == "765432"
    assert "kept 765432" in window.status.text()
    results["driver_mismatch_shows_reason_and_verified_previous_rate"] = True

    scan_started.clear()
    hold_scan[0] = True
    QTest.mouseClick(window.refresh, Qt.LeftButton)
    wait_for(scan_started.is_set)
    assert "COM51" in scan_calls[-1][1]
    QTest.mouseClick(window.refresh, Qt.LeftButton)
    wait_for(lambda: not window.port_scan)
    hold_scan[0] = False
    results["connected_scan_excludes_active_port_and_cancels"] = True

    child = MonitorWindow()
    wait_for(lambda: not child.port_scan)
    assert child.baud.currentText() == "115200"
    child.close()
    wait_for(lambda: child not in MonitorWindow.windows)
    results["new_window_settings_independent"] = True

    scan_started.clear()
    hold_scan[0] = True
    QTest.mouseClick(window.refresh, Qt.LeftButton)
    wait_for(scan_started.is_set)
    window.close()
    wait_for(lambda: window not in MonitorWindow.windows)
    assert writer.finished.is_set() and not writer.failure
    log = (writer.directory / "session.log").read_text(encoding="utf-8")
    assert "BAUD" in log and "AUTO" not in log
    assert (writer.directory / "tx.bin").read_bytes() == b"v"
    results["close_cancels_scan_and_finishes_recording"] = True

    # Native USB CDC ports accept configuration and report 0 baud via GetCommState.
    cdc_writes = []
    class ZeroBaudPort:
        in_waiting = 0
        def __init__(self, baud): self.applied = [baud]
        @property
        def baudrate(self): return 0
        @baudrate.setter
        def baudrate(self, rate): self.applied.append(rate)
        def open(self): pass
        def read(self, size): time.sleep(0.005); return b""
        def write(self, data): cdc_writes.append((self.applied[-1], data)); return len(data)
        def close(self): pass

    cdc_window = MonitorWindow()
    cdc_window.show()
    wait_for(lambda: not cdc_window.port_scan)
    cdc_window.session.factory = lambda *a, **k: ZeroBaudPort(k["baudrate"])
    cdc_window.port.setCurrentIndex(cdc_window.port.findData("COM51"))
    cdc_window.baud.setCurrentText("115200")
    QTest.mouseClick(cdc_window.open_button, Qt.LeftButton)
    wait_for(lambda: cdc_window.connected)
    assert "115200 baud (USB CDC; driver reports 0)" in cdc_window.status.text(), cdc_window.status.text()
    assert "Native USB CDC" in cdc_window.status.toolTip()
    cdc_window.send_edit.setPlainText("ping")
    QTest.mouseClick(cdc_window.send_button, Qt.LeftButton)
    wait_for(lambda: bool(cdc_writes))
    assert cdc_writes == [(115200, b"ping")]
    select_preset(cdc_window.baud, "921600")
    wait_for(lambda: cdc_window.session.current_baud == 921600 and not cdc_window.baud_pending)
    assert cdc_window.connected
    assert "921600 baud (USB CDC; driver reports 0)" in cdc_window.status.text(), cdc_window.status.text()
    cdc_window.close()
    wait_for(lambda: cdc_window not in MonitorWindow.windows)
    results["native_usb_cdc_zero_baud_open_and_switch"] = True

    # Clicking Open port during an active scan auto-cancels the scan and opens the port.
    import serial
    scan_open_attempts = [0]
    class TransientBusyPort:
        in_waiting = 0
        baudrate = 115200
        def open(self):
            scan_open_attempts[0] += 1
            if scan_open_attempts[0] <= 2:
                raise serial.SerialException("transient busy")
        def read(self, size):
            time.sleep(0.005)
            return b""
        def close(self):
            pass

    scan_open_win = MonitorWindow()
    scan_open_win.show()
    wait_for(lambda: not scan_open_win.port_scan)
    scan_open_win.session.factory = lambda *a, **k: TransientBusyPort()
    scan_started.clear()
    hold_scan[0] = True
    QTest.mouseClick(scan_open_win.refresh, Qt.LeftButton)
    wait_for(scan_started.is_set)
    assert scan_open_win.port_scan
    scan_open_win.port.setCurrentIndex(scan_open_win.port.findData("COM51"))
    QTest.mouseClick(scan_open_win.open_button, Qt.LeftButton)
    assert scan_open_win.scan_stop.is_set()
    hold_scan[0] = False
    wait_for(lambda: not scan_open_win.port_scan and scan_open_win.connected)
    assert scan_open_attempts[0] == 3
    assert "#b52937" not in scan_open_win.status.styleSheet()
    QTest.mouseClick(scan_open_win.open_button, Qt.LeftButton)
    wait_for(lambda: not scan_open_win.connected and not scan_open_win.session.is_alive())

    # Clicking Cancel open while waiting for a scan to stop aborts opening cleanly.
    scan_started.clear()
    hold_scan[0] = True
    QTest.mouseClick(scan_open_win.refresh, Qt.LeftButton)
    wait_for(scan_started.is_set)
    QTest.mouseClick(scan_open_win.open_button, Qt.LeftButton)
    assert scan_open_win.pending_open is not None
    assert scan_open_win.open_button.text() == "Cancel open"
    QTest.mouseClick(scan_open_win.open_button, Qt.LeftButton)
    assert scan_open_win.pending_open is None
    assert scan_open_win.open_button.text() == "Open port"
    hold_scan[0] = False
    wait_for(lambda: not scan_open_win.port_scan)
    assert not scan_open_win.connected and not scan_open_win.session.is_alive()
    scan_open_win.close()
    wait_for(lambda: scan_open_win not in MonitorWindow.windows)
    results["open_during_scan_auto_cancels_and_opens"] = True

(output / "feature_results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
print(json.dumps(results, indent=2))
faulthandler.cancel_dump_traceback_later()

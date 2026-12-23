"""Search, rate UI and late-start recording integration using software loopback."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "windows")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QTextCursor
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication
from main import MonitorWindow, VERSION

app = QApplication([])
app.setStyle("Fusion")
app.setQuitOnLastWindowClosed(False)
output = Path(__file__).resolve().parents[1] / "test-output"
output.mkdir(exist_ok=True)
results = {"version": VERSION}


def wait_for(predicate, timeout=6):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        QTest.qWait(5)
    raise AssertionError("GUI wait timed out")


def displayed(window):
    return not window.session.display.size and not window.render_queue.size


with patch("main.scan_ports", lambda notify, *args, **kwargs: notify("ports", [])):
    window = MonitorWindow()
    window.show()
    wait_for(lambda: not window.port_scan)
    window.timestamps.setChecked(False)
    window.session._record("RX", "boot 😀\nReady\nready\nReady\n".encode())
    wait_for(lambda: displayed(window))
    original = window.receive.toPlainText()
    window.search_edit.setText("ready")
    assert window.find_received(restart=True)
    first = window.receive.textCursor().selectionStart()
    assert window.receive.textCursor().selectedText() == "Ready"
    assert not window.autoscroll.isChecked()
    assert window.find_received()
    second = window.receive.textCursor().selectionStart()
    assert second > first
    assert window.receive.textCursor().selectedText() == "ready"
    assert window.find_received(backward=True)
    assert window.receive.textCursor().selectionStart() == first
    assert window.find_received(backward=True)
    assert window.search_status.text() == "Found (wrapped)"
    assert window.receive.textCursor().selectionStart() > second
    window.search_case.setChecked(True)
    assert window.find_received(restart=True)
    assert window.receive.textCursor().selectedText() == "ready"
    assert window.find_received()
    assert window.receive.textCursor().selectionStart() == second
    assert window.receive.toPlainText() == original
    color_cursor = QTextCursor(window.receive.document())
    color_cursor.setPosition(first + 1)
    assert color_cursor.charFormat().foreground().color().name() == "#14745e"
    window.search_edit.setText("missing")
    assert not window.find_received(restart=True)
    assert window.search_status.text() == "Not found"
    assert not window.receive.extraSelections()
    window.search_edit.clear()
    assert not window.search_next.isEnabled()
    assert not window.receive.extraSelections()
    results["literal_case_forward_backward_wrap_unicode_color"] = True

    window.search_edit.setText("Ready")
    assert window.find_received(restart=True)
    window.receive.setFocus()
    QTest.keyClick(window, Qt.Key_F, Qt.ControlModifier)
    wait_for(window.search_edit.hasFocus)
    QTest.keyClick(window.search_edit, Qt.Key_F3)
    assert window.receive.textCursor().selectionStart() > first
    QTest.keyClick(window.search_edit, Qt.Key_F3, Qt.ShiftModifier)
    assert window.receive.textCursor().selectionStart() == first
    QTest.keyClick(window.search_edit, Qt.Key_Escape)
    assert window.search_edit.text() == ""
    results["search_shortcuts"] = True

    window.clear_history()
    window.hex_view.setChecked(True)
    window.session._record("RX", b"\xa0\x01\xff")
    window.session._record("TX", b"\xbe\xef")
    wait_for(lambda: displayed(window))
    window.search_case.setChecked(False)
    window.search_edit.setText("a0 01")
    assert window.find_received(restart=True)
    assert window.receive.textCursor().selectedText() == "A0 01"
    window.search_edit.setText("BE EF")
    assert window.find_received(restart=True)
    window.show_sent.setChecked(False)
    wait_for(lambda: displayed(window))
    assert not window.find_received(restart=True)
    assert not window.receive.extraSelections()
    window.clear_history()
    assert not window.find_received(restart=True)
    results["hex_hidden_sent_clear_and_rebuild"] = True
    window.hex_view.setChecked(False)
    window.receive.document().setMaximumBlockCount(3)
    window.session._record("RX", b"old-match\n")
    wait_for(lambda: displayed(window))
    window.search_edit.setText("old-match")
    assert window.find_received(restart=True)
    window.session._record("RX", b"new-1\nnew-2\nnew-3\nnew-4\n")
    wait_for(lambda: displayed(window))
    assert not window.find_received(restart=True)
    assert not window.receive.extraSelections()
    results["evicted_matches_are_not_retained"] = True
    window.close()
    wait_for(lambda: window not in MonitorWindow.windows)

    live = MonitorWindow()
    live.show()
    wait_for(lambda: not live.port_scan)
    live.port.setCurrentIndex(live.port.findData("loop://"))
    live.baud.setCurrentText("921600")
    live.toggle_port()
    wait_for(lambda: live.connected)
    live.timestamps.setChecked(False)
    live.session.send(b"READY\n")
    wait_for(lambda: displayed(live) and "READY" in live.receive.toPlainText())
    live.search_edit.setText("READY")
    assert live.find_received(restart=True)
    live.session.send(b"after-search\n")
    wait_for(lambda: displayed(live) and live.session.counters() == (19, 19))
    assert "after-search" in live.receive.toPlainText()
    assert live.receive.extraSelections()[0].cursor.selectedText() == "READY"
    assert not live.autoscroll.isChecked()
    base_rx, base_tx = live.session.counters()
    with tempfile.TemporaryDirectory() as temp:
        live.start_recording_at(Path(temp))
        wait_for(lambda: live.recording)
        writer = live.session.writers[-1]
        live.pause.setChecked(True)
        live.session.send(b"x" * 32768)
        wait_for(lambda: live.session.counters() == (base_rx + 32768, base_tx + 32768))
        wait_for(lambda: live.rate_meter.rates[0] > 0 and live.rate_meter.rates[1] > 0)
        assert "/s" in live.stats.text()
        counts = live.session.counters()
        live.clear_history()
        assert live.session.counters() == counts
        wait_for(lambda: live.rate_meter.rates == (0, 0), timeout=3)
        assert "0 B/s" in live.stats.text()
        live.pause.setChecked(False)
        live.search_edit.clear()
        live.session.send(b"READY\nSample 0001  OK\nSample 0002  OK\n")
        wait_for(lambda: "0002" in live.receive.toPlainText())
        live.search_edit.setText("OK")
        assert live.find_received(restart=True)
        assert live.session.connected_event.is_set()
        live.resize(1180, 840)
        app.processEvents()
        live.grab().save(str(output / "search_rates_1180.png"))
        live.resize(1000, 700)
        app.processEvents()
        assert live.search_next.geometry().right() < live.search_next.parentWidget().width()
        assert live.stats.geometry().bottom() <= live.centralWidget().height()
        live.grab().save(str(output / "search_rates_minimum.png"))
        live.close()
        wait_for(lambda: live not in MonitorWindow.windows)
        log = (writer.directory / "session.log").read_text(encoding="utf-8")
        assert '"port": "loop://"' in log and '"baudrate": 921600' in log
        assert '"state": "connected"' in log
        assert "CLOSED: requested" in log
        assert "SUMMARY recorded RX " in log
        assert (writer.directory / "rx.bin").read_bytes().startswith(b"x" * 32768)
        assert (writer.directory / "rx.bin").read_bytes() == (writer.directory / "tx.bin").read_bytes()
    results["live_rates_pause_clear_idle_search_recording_and_close"] = True
    results["default_and_minimum_layout_screenshots"] = True

(output / "search_rates_results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
print(json.dumps(results, indent=2))

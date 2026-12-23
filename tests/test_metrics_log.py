"""Rates and recording metadata without physical ports."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from serial_core import LogNote, RateMeter, SerialSession, format_rate
from ui_text import APP_NAME, VERSION


def until(predicate, timeout=4):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("Timed out")


class RateTests(unittest.TestCase):
    def test_actual_elapsed_time_idle_and_refresh_interval(self):
        meter = RateMeter(now=10)
        self.assertEqual(meter.update(100, 50, now=10.25), (0, 0))
        self.assertEqual(meter.update(1024, 512, now=10.5), (2048, 1024))
        self.assertEqual(meter.update(2048, 1024, now=12.5), (512, 256))
        self.assertEqual(meter.update(2048, 1024, now=13), (0, 0))

    def test_counter_reset_cannot_make_negative_rates(self):
        meter = RateMeter(now=0)
        self.assertEqual(meter.update(100, 200, now=1), (100, 200))
        self.assertEqual(meter.update(0, 0, now=2), (0, 0))
        self.assertEqual(meter.update(100, 50, now=3), (100, 50))
        self.assertEqual(meter.update(200, 200, now=3), (100, 50))

    def test_display_units(self):
        self.assertEqual(format_rate(0), "0 B/s")
        self.assertEqual(format_rate(100), "100 B/s")
        self.assertEqual(format_rate(1536), "1.5 KiB/s")
        self.assertEqual(format_rate(2 * 1024 * 1024), "2.00 MiB/s")


class LogTests(unittest.TestCase):
    def stop_session(self, session):
        session.close()
        if session.thread:
            session.thread.join(3)
        session.stop_recording()
        for writer in session.writers:
            writer.finished.wait(3)

    def test_notes_keep_multiline_errors_on_one_comment_line(self):
        line = LogNote(0, "bad\r\nSTOP: fake").log_line()
        self.assertEqual(line.count("\n"), 1)
        self.assertIn("bad\\r\\nSTOP: fake", line)

    def test_start_mid_connection_captures_current_settings_and_recorded_totals(self):
        session = SerialSession()
        self.addCleanup(self.stop_session, session)
        session.open(dict(port="loop://", baudrate=921600, bytesize=8, parity="N", stopbits=1),
                     device_metadata={"uid": "AABBCCDDEEFF", "firmware": "demo"})
        until(session.connected_event.is_set)
        session.send(b"before")
        until(lambda: session.counters() == (6, 6))
        session.set_baudrate(2000000)
        until(lambda: session.current_baud == 2000000)
        with tempfile.TemporaryDirectory() as temp:
            writer = session.start_recording(Path(temp) / "capture")
            until(writer.ready.is_set)
            session.send(b"after")
            until(lambda: session.counters() == (11, 11))
            self.stop_session(session)
            text = (writer.directory / "session.log").read_text(encoding="utf-8")
            self.assertIn(f"{APP_NAME} {VERSION}", text)
            context_line = next(line for line in text.splitlines() if "] CONTEXT " in line)
            context = json.loads(context_line.split("] CONTEXT ", 1)[1])
            self.assertEqual(context["state"], "connected")
            self.assertEqual(context["baudrate"], 2000000)
            self.assertEqual(context["port"], "loop://")
            self.assertEqual((context["bytesize"], context["parity"], context["stopbits"]), (8, "N", 1))
            self.assertFalse(context["dtr"])
            self.assertFalse(context["rts"])
            self.assertEqual(context["device"]["uid"], "AABBCCDDEEFF")
            self.assertIn("SUMMARY recorded RX 5 B | TX 5 B", text)
            self.assertEqual((writer.directory / "rx.bin").read_bytes(), b"after")
            self.assertEqual((writer.directory / "tx.bin").read_bytes(), b"after")

    def test_open_error_and_new_connection_parameters_are_logged(self):
        session = SerialSession(factory=lambda *args, **kwargs: (_ for _ in ()).throw(OSError("busy\nport")))
        self.addCleanup(self.stop_session, session)
        with tempfile.TemporaryDirectory() as temp:
            writer = session.start_recording(Path(temp) / "capture")
            until(writer.ready.is_set)
            session.open(dict(port="COM_TEST", baudrate=921600, bytesize=7, parity="E", stopbits=2))
            until(lambda: not session.is_alive())
            self.stop_session(session)
            text = (writer.directory / "session.log").read_text(encoding="utf-8")
            self.assertIn('"state": "disconnected"', text)
            self.assertIn('"parity": "E"', text)
            self.assertIn("OPEN FAILED: busy\\nport", text)
            self.assertIn("CLOSED: error", text)
            self.assertTrue(text.endswith("STOP: recording closed normally\n"))

    def test_live_baud_changes_and_write_failure_are_logged(self):
        class Port:
            in_waiting = 0
            def __init__(self):
                self._baudrate = 115200
            @property
            def baudrate(self):
                return self._baudrate
            @baudrate.setter
            def baudrate(self, rate):
                if rate == 123:
                    raise ValueError("unsupported")
                self._baudrate = rate
            def open(self):
                pass
            def close(self):
                pass
            def read(self, size):
                time.sleep(0.005)
                return b""
            def write(self, data):
                import serial
                raise serial.SerialTimeoutException("driver timed out")
        session = SerialSession(factory=lambda *args, **kwargs: Port())
        self.addCleanup(self.stop_session, session)
        with tempfile.TemporaryDirectory() as temp:
            writer = session.start_recording(Path(temp) / "capture")
            until(writer.ready.is_set)
            session.open(dict(port="COM_TEST", baudrate=115200))
            until(session.connected_event.is_set)
            session.set_baudrate(123)
            until(lambda: not session.baud_changing_event.is_set())
            session.set_baudrate(921600)
            until(lambda: session.current_baud == 921600)
            session.send(b"v")
            until(lambda: not session.is_alive())
            self.stop_session(session)
            text = (writer.directory / "session.log").read_text(encoding="utf-8")
            self.assertIn("BAUD REJECTED 123; kept 115200", text)
            self.assertIn("BAUD 115200 -> 921600", text)
            self.assertIn("WRITE TIMEOUT", text)
            self.assertIn("CLOSED: error", text)
            self.assertIn("SUMMARY recorded RX 0 B | TX 0 B", text)


if __name__ == "__main__":
    unittest.main()

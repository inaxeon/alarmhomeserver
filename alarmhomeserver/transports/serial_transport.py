"""
--------------------------------------------------------------------------------
Alarm Home Server
Reverse engineered server for Climax alarm systems
Matthew Millman (inaxeon@hotmail.com)
--------------------------------------------------------------------------------
serial_transport.py:
Transport for legacy Yale panels (HSA6400/EF-PANEL) running the serial remote
control firmware patch. See the SERIAL_PROTOCOL.md document which accompanies
that project for the full protocol definition.

Every line in both directions is printable ASCII, ends with `|XX\\n` where XX is
a CRC-8 of the text before the bar, and multi-line "list" replies are terminated
by an empty line. Unsolicited messages may arrive at any time, including between
a command and its reply.
--------------------------------------------------------------------------------
This program is free software; you can redistribute it and/or
modify it under the terms of the GNU General Public License
as published by the Free Software Foundation; either version 2
of the License, or (at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program; If not, see <http://www.gnu.org/licenses/>.
--------------------------------------------------------------------------------
"""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from typing import Callable, Optional

import serial

logger = logging.getLogger(__name__)

BAUD_RATE = 9600

# Replies which consist of a header line followed by one line per entry and an empty terminator.
LIST_LETTERS = "SLUF"

# Waiting longer than this for the next line of a list means the panel gave up part way through.
LIST_LINE_TIMEOUT_SECONDS = 3.0

_MAX_LINE_LENGTH = 256
_PIN_PREFIX = re.compile(r"^\d{4} ")
_USER_ENTRY_PIN = re.compile(r"^(\d+) \d{4} ")


def crc8(text: str) -> int:
    # Polynomial 0x07, initial value 0, MSB first, no reflection, no final XOR.
    crc = 0
    for char in text.encode("ascii", "replace"):
        crc ^= char
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def split_crc(line: str) -> Optional[str]:
    """Returns the text of a received line, or None if its CRC is missing or wrong."""
    text, bar, digits = line.rpartition("|")
    if bar and re.fullmatch(r"[0-9A-Fa-f]{2}", digits) and int(digits, 16) == crc8(text):
        return text
    return None


def frame_line(text: str) -> bytes:
    return f"{text}|{crc8(text):02X}\n".encode("ascii")


def _redact(text: str) -> str:
    return _PIN_PREFIX.sub("**** ", text)


class SerialTransport:
    """
    Implements PanelTransport over a serial port.

    send_command(body, context_handle, ...): body is the complete line to send, minus the CRC (the
    panel adds its PIN), and context_handle is the letter(s) which the reply starts with. A reply
    starting with '*' (the panel's generic error) always completes the command. The reply is
    returned as the line, or for list replies the header and entries joined by newlines.

    Anything which isn't the reply to the outstanding command is passed to the message callback as
    (message, False), on a dedicated thread so the callback may itself send commands.
    """

    def __init__(
        self, identifier: str, port_name: str, port: Optional[serial.SerialBase] = None, log_traffic: bool = False
    ):
        self.ip_address: Optional[str] = None
        self._identifier = identifier
        self._port_name = port_name
        self._port = port
        self._log_traffic = log_traffic

        self._callback: Optional[Callable[[str, bool], None]] = None
        self._stop_event = threading.Event()
        self._closed = False
        self._reader: Optional[threading.Thread] = None
        self._dispatcher: Optional[threading.Thread] = None
        self._unsolicited: "queue.Queue[Optional[str]]" = queue.Queue()

        self._write_lock = threading.Lock()
        self._command_lock = threading.Lock()
        self._expect_lock = threading.Lock()
        self._expected_letters: Optional[str] = None
        self._reply: Optional[str] = None
        self._reply_event = threading.Event()

    @property
    def is_open(self) -> bool:
        return not self._closed

    def open(self) -> None:
        if self._port is None:
            self._port = serial.Serial(
                self._port_name,
                BAUD_RATE,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                timeout=0.25,
                write_timeout=2,
            )

        self._reader = threading.Thread(target=self._read_loop, name=f"serial-rx-{self._identifier}", daemon=True)
        self._dispatcher = threading.Thread(
            target=self._dispatch_loop, name=f"serial-dispatch-{self._identifier}", daemon=True
        )
        self._reader.start()
        self._dispatcher.start()

    def get_mac_address(self) -> Optional[str]:
        return self._identifier

    def set_message_received(self, callback: Callable[[str, bool], None]) -> None:
        self._callback = callback

    def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stop_event.set()
        self._unsolicited.put(None)
        # Release anything waiting for a reply.
        self._reply_event.set()

        try:
            if self._port is not None:
                self._port.close()
        except Exception:
            logger.debug("Error closing serial port %s", self._port_name, exc_info=True)

    def send_command(
        self, body: str, context_handle: str, timeout_seconds: float, cancel_event: Optional[object] = None
    ) -> Optional[str]:
        if self._closed:
            return None

        # The panel silently drops a command sent while another is unanswered.
        if not self._command_lock.acquire(timeout=timeout_seconds):
            logger.warning("Panel '%s': Timed out waiting for the serial port to become free", self._identifier)
            return None

        try:
            with self._expect_lock:
                self._expected_letters = context_handle
                self._reply = None
                self._reply_event.clear()

            try:
                if self._log_traffic:
                    logger.info("TX [%s]: %s|%02X", self._identifier, _redact(body), crc8(body))
                with self._write_lock:
                    self._port.write(frame_line(body))
                    self._port.flush()
            except Exception as ex:
                logger.error("Panel '%s': Serial write failed: %s", self._identifier, ex)
                self._fail()
                return None

            self._reply_event.wait(timeout_seconds)

            with self._expect_lock:
                self._expected_letters = None
                reply, self._reply = self._reply, None
            return reply
        finally:
            self._command_lock.release()

    def _fail(self) -> None:
        # The port went away. Panel polling will notice and remove the panel.
        self.stop()

    def _read_loop(self) -> None:
        buffer = bytearray()
        list_header: Optional[str] = None
        list_lines: list[str] = []
        list_last_line_at = 0.0

        while not self._stop_event.is_set():
            try:
                data = self._port.read(getattr(self._port, "in_waiting", 0) or 1)
            except Exception as ex:
                if not self._stop_event.is_set():
                    logger.error("Panel '%s': Serial read failed: %s", self._identifier, ex)
                    self._fail()
                return

            if not data:
                continue

            buffer += data
            if len(buffer) > _MAX_LINE_LENGTH and b"\n" not in buffer:
                buffer.clear()  # Line noise.
                continue

            while True:
                end = buffer.find(b"\n")
                if end < 0:
                    break
                raw = bytes(buffer[:end])
                del buffer[: end + 1]

                # The panel only sends printable ASCII, anything else is noise. The CRC must still match without it.
                text = split_crc("".join(chr(c) for c in raw if 32 <= c < 127))
                if text is None:
                    if raw.strip():
                        logger.debug("Panel '%s': Ignored line with bad CRC: %r", self._identifier, raw)
                        if self._log_traffic:
                            logger.info("RX [%s]: (bad CRC, ignored) %r", self._identifier, raw)
                    continue

                if self._log_traffic:
                    # Entries of the user list contain everyone's PIN. The CRC shown is that of the unmasked line.
                    shown = _USER_ENTRY_PIN.sub(r"\1 **** ", text) if list_header and list_header[0] == "U" else text
                    logger.info("RX [%s]: %s|%02X", self._identifier, shown, crc8(text))

                now = time.monotonic()

                if list_header is not None:
                    if now - list_last_line_at > LIST_LINE_TIMEOUT_SECONDS:
                        logger.warning("Panel '%s': Abandoned an incomplete '%s' list", self._identifier, list_header[:1])
                        list_header = None
                    elif text == "":
                        self._deliver("\n".join([list_header] + list_lines))
                        list_header = None
                        continue
                    else:
                        list_lines.append(text)
                        list_last_line_at = now
                        continue

                if not text:
                    continue

                if text[0] in LIST_LETTERS:
                    list_header = text
                    list_lines = []
                    list_last_line_at = now
                else:
                    self._deliver(text)

    def _deliver(self, message: str) -> None:
        with self._expect_lock:
            expected = self._expected_letters
            if expected is not None and (message[0] == "*" or message[0] in expected):
                self._expected_letters = None
                self._reply = message
                self._reply_event.set()
                return

        self._unsolicited.put(message)

    def _dispatch_loop(self) -> None:
        while True:
            message = self._unsolicited.get()
            if message is None or self._stop_event.is_set():
                return

            callback = self._callback
            if callback is None:
                continue

            try:
                callback(message, False)
            except Exception:
                logger.exception("Panel '%s': Failure processing message", self._identifier)

"""High-level interface to a GSM modem over a USB serial port.

Works with most AT-command modems: Huawei/ZTE USB dongles, SIMCom SIM800/
SIM900/SIM7600 modules, Quectel modules, and phones exposing a modem
interface. Communication is done through pyserial; SMS bodies are encoded and
decoded with the PDU helpers so Unicode (Persian, emoji, ...) works.
"""

from __future__ import annotations

import glob
import time
from dataclasses import dataclass

import serial

from . import pdu


class ModemError(RuntimeError):
    """Raised when the modem returns an error or an unexpected response."""


@dataclass
class StoredSms:
    index: int
    status: str  # "REC UNREAD", "REC READ", ...
    sender: str
    timestamp: str
    text: str


def list_serial_ports() -> list[str]:
    """Return candidate serial device paths on Linux."""
    ports = sorted(
        glob.glob("/dev/ttyUSB*")
        + glob.glob("/dev/ttyACM*")
        + glob.glob("/dev/serial/by-id/*")
    )
    return ports


class GsmModem:
    """Connect to a GSM modem and send/receive SMS.

    Usage::

        with GsmModem("/dev/ttyUSB0") as modem:
            modem.send_sms("+989120000000", "سلام دنیا")
            for sms in modem.read_all_sms():
                print(sms.sender, sms.text)

    If ``port`` is None the first available serial port is used.
    """

    def __init__(
        self,
        port: str | None = None,
        baudrate: int = 115200,
        timeout: float = 5.0,
    ) -> None:
        if port is None:
            ports = list_serial_ports()
            if not ports:
                raise ModemError(
                    "No serial port found. Plug in the modem and check "
                    "`ls /dev/ttyUSB* /dev/ttyACM*`."
                )
            port = ports[0]
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self._serial: serial.Serial | None = None

    # --- connection management --------------------------------------------

    def open(self) -> "GsmModem":
        self._serial = serial.Serial(
            self.port, self.baudrate, timeout=self.timeout
        )
        time.sleep(0.2)
        self._serial.reset_input_buffer()
        # Basic handshake + sane defaults.
        self._cmd("AT")
        self._cmd("ATE0")  # turn echo off so parsing is predictable
        return self

    def close(self) -> None:
        if self._serial is not None and self._serial.is_open:
            self._serial.close()
        self._serial = None

    def __enter__(self) -> "GsmModem":
        return self.open()

    def __exit__(self, *exc) -> None:
        self.close()

    # --- low-level AT plumbing --------------------------------------------

    def _write(self, data: str) -> None:
        assert self._serial is not None, "modem not opened"
        self._serial.write(data.encode("ascii"))
        self._serial.flush()

    def _read_until_result(self, timeout: float | None = None) -> list[str]:
        """Read lines until a final result code (OK/ERROR/...) is seen."""
        assert self._serial is not None, "modem not opened"
        deadline = time.time() + (timeout if timeout is not None else self.timeout)
        lines: list[str] = []
        final = ("OK", "ERROR", "NO CARRIER", "NO DIALTONE", "BUSY")
        while time.time() < deadline:
            raw = self._serial.readline()
            if not raw:
                continue
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            lines.append(line)
            if line in final or line.startswith("+CME ERROR") or line.startswith(
                "+CMS ERROR"
            ):
                return lines
        raise ModemError(f"Timeout waiting for modem response; got {lines!r}")

    def _cmd(self, command: str, timeout: float | None = None) -> list[str]:
        """Send an AT command and return the response lines (without final OK)."""
        self._write(command + "\r")
        lines = self._read_until_result(timeout)
        if any(
            l == "ERROR" or l.startswith("+CME ERROR") or l.startswith("+CMS ERROR")
            for l in lines
        ):
            raise ModemError(f"Command {command!r} failed: {lines!r}")
        return [l for l in lines if l != "OK"]

    # --- public diagnostics -----------------------------------------------

    def signal_quality(self) -> int:
        """Return RSSI as reported by AT+CSQ (0-31, or 99 if unknown)."""
        for line in self._cmd("AT+CSQ"):
            if line.startswith("+CSQ:"):
                return int(line.split(":")[1].split(",")[0])
        raise ModemError("Could not read signal quality")

    def network_registered(self) -> bool:
        """True if registered to the home network or roaming (AT+CREG)."""
        for line in self._cmd("AT+CREG?"):
            if line.startswith("+CREG:"):
                stat = int(line.split(":")[1].split(",")[1])
                return stat in (1, 5)
        return False

    def wait_for_network(self, timeout: float = 60.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.network_registered():
                return
            time.sleep(2)
        raise ModemError("Modem did not register to the network in time")

    # --- sending -----------------------------------------------------------

    def send_sms(self, number: str, text: str) -> None:
        """Send an SMS using PDU mode (full Unicode support)."""
        assert self._serial is not None, "modem not opened"
        pdu_hex, tpdu_len = pdu.encode_submit(number, text)

        self._cmd("AT+CMGF=0")  # PDU mode
        # Prompt with the TPDU length, then send the PDU terminated by Ctrl-Z.
        self._write(f"AT+CMGS={tpdu_len}\r")
        time.sleep(0.3)
        self._write(pdu_hex + "\x1a")
        lines = self._read_until_result(timeout=max(self.timeout, 15.0))
        if any(l.startswith("+CMS ERROR") or l == "ERROR" for l in lines):
            raise ModemError(f"Sending failed: {lines!r}")

    # --- receiving ---------------------------------------------------------

    def read_all_sms(self, only_unread: bool = False) -> list[StoredSms]:
        """Read messages from the modem/SIM storage using PDU mode."""
        assert self._serial is not None, "modem not opened"
        self._cmd("AT+CMGF=0")  # PDU mode
        # 4 = ALL, 0 = received unread (and mark as read on some modems)
        stat = 0 if only_unread else 4
        lines = self._cmd(f"AT+CMGL={stat}", timeout=max(self.timeout, 15.0))

        results: list[StoredSms] = []
        i = 0
        while i < len(lines):
            header = lines[i]
            if header.startswith("+CMGL:") and i + 1 < len(lines):
                meta = header[len("+CMGL:"):].split(",")
                index = int(meta[0].strip())
                stat_code = meta[1].strip()
                pdu_hex = lines[i + 1].strip()
                try:
                    incoming = pdu.decode_deliver(pdu_hex)
                    results.append(
                        StoredSms(
                            index=index,
                            status=_status_text(stat_code),
                            sender=incoming.sender,
                            timestamp=incoming.timestamp,
                            text=incoming.text,
                        )
                    )
                except Exception:
                    pass  # skip PDUs we cannot parse rather than abort
                i += 2
            else:
                i += 1
        return results

    def delete_sms(self, index: int) -> None:
        self._cmd(f"AT+CMGD={index}")

    def delete_all_sms(self) -> None:
        """Delete every message in storage (AT+CMGD with delflag=4)."""
        self._cmd("AT+CMGD=1,4")

    def wait_for_sms(
        self, poll_interval: float = 5.0, timeout: float | None = None
    ) -> list[StoredSms]:
        """Poll storage until at least one unread message arrives.

        Returns the new (unread) messages. ``timeout=None`` waits forever.
        """
        deadline = None if timeout is None else time.time() + timeout
        while True:
            new = self.read_all_sms(only_unread=True)
            if new:
                return new
            if deadline is not None and time.time() >= deadline:
                return []
            time.sleep(poll_interval)


def _status_text(code: str) -> str:
    mapping = {
        "0": "REC UNREAD",
        "1": "REC READ",
        "2": "STO UNSENT",
        "3": "STO SENT",
        "4": "ALL",
    }
    return mapping.get(code.strip().strip('"'), code)

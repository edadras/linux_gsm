"""High-level interface to a GSM modem over a USB serial port.

Works with most AT-command modems: Huawei/ZTE USB dongles, SIMCom SIM800/
SIM900/SIM7600 modules, Quectel modules, and phones exposing a modem
interface. Communication is done through pyserial; SMS bodies are encoded and
decoded with the PDU helpers so Unicode (Persian, emoji, ...) and long
multipart messages work correctly.
"""

from __future__ import annotations

import glob
import logging
import random
import time
from dataclasses import dataclass, field
from typing import Callable

import serial

from . import pdu

log = logging.getLogger("gsm_sms")


class ModemError(RuntimeError):
    """Raised when the modem returns an error or an unexpected response."""


@dataclass
class StoredSms:
    index: int
    status: str  # "REC UNREAD", "REC READ", ...
    sender: str
    timestamp: str
    text: str
    all_indices: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.all_indices:
            self.all_indices = [self.index]


def list_serial_ports() -> list[str]:
    """Return candidate serial device paths on Linux."""
    return sorted(
        glob.glob("/dev/ttyUSB*")
        + glob.glob("/dev/ttyACM*")
        + glob.glob("/dev/serial/by-id/*")
    )


# Final result codes that terminate an AT response.
_FINAL_OK = ("OK",)
_FINAL_ERR = ("ERROR", "NO CARRIER", "NO DIALTONE", "BUSY")


def _is_error_line(line: str) -> bool:
    return (
        line in _FINAL_ERR
        or line.startswith("+CME ERROR")
        or line.startswith("+CMS ERROR")
    )


class GsmModem:
    """Connect to a GSM modem and send/receive SMS.

    Example::

        with GsmModem("/dev/ttyUSB0", pin="1234") as modem:
            modem.wait_for_network()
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
        pin: str | None = None,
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
        self.pin = pin
        self._serial: serial.Serial | None = None

    # --- connection management --------------------------------------------

    def open(self) -> "GsmModem":
        self._serial = serial.Serial(self.port, self.baudrate, timeout=self.timeout)
        time.sleep(0.2)
        self._serial.reset_input_buffer()
        self._cmd("AT")          # handshake
        self._cmd("ATE0")        # echo off -> predictable parsing
        try:
            self._cmd("AT+CMEE=1")   # numeric/extended error reporting
        except ModemError:
            pass
        if self.pin is not None:
            self.unlock_sim(self.pin)
        self._cmd("AT+CMGF=0")   # PDU mode for all SMS operations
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
        log.debug(">> %r", data)
        self._serial.write(data.encode("ascii"))
        self._serial.flush()

    def _read_until_result(self, timeout: float | None = None) -> list[str]:
        """Read lines until a final result code is seen."""
        assert self._serial is not None, "modem not opened"
        deadline = time.time() + (timeout if timeout is not None else self.timeout)
        lines: list[str] = []
        while time.time() < deadline:
            raw = self._serial.readline()
            if not raw:
                continue
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            log.debug("<< %r", line)
            lines.append(line)
            if line in _FINAL_OK or _is_error_line(line):
                return lines
        raise ModemError(f"Timeout waiting for modem response; got {lines!r}")

    def _read_until_prompt(self, timeout: float | None = None) -> None:
        """Wait for the '>' prompt the modem shows after AT+CMGS=<len>."""
        assert self._serial is not None, "modem not opened"
        deadline = time.time() + (timeout if timeout is not None else self.timeout)
        buf = b""
        while time.time() < deadline:
            ch = self._serial.read(1)
            if not ch:
                continue
            buf += ch
            if b">" in buf:
                return
            if b"ERROR" in buf:
                raise ModemError(f"Modem rejected send prompt: {buf!r}")
        raise ModemError("Timeout waiting for '>' send prompt")

    def _read_until_match(self, prefix: str, timeout: float | None = None) -> str:
        """Read lines until one starts with ``prefix`` (used for async URCs)."""
        assert self._serial is not None, "modem not opened"
        deadline = time.time() + (timeout if timeout is not None else self.timeout)
        while time.time() < deadline:
            raw = self._serial.readline()
            if not raw:
                continue
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            log.debug("<< %r", line)
            if line.startswith(prefix):
                return line
            if _is_error_line(line):
                raise ModemError(f"Modem error while waiting for {prefix!r}: {line}")
        raise ModemError(f"Timeout waiting for {prefix!r}")

    def _cmd(self, command: str, timeout: float | None = None) -> list[str]:
        """Send an AT command and return its response lines (without final OK)."""
        self._write(command + "\r")
        lines = self._read_until_result(timeout)
        if any(_is_error_line(l) for l in lines):
            raise ModemError(f"Command {command!r} failed: {lines!r}")
        return [l for l in lines if l not in _FINAL_OK]

    # --- SIM / diagnostics -------------------------------------------------

    def pin_status(self) -> str:
        """Return the AT+CPIN? state, e.g. 'READY', 'SIM PIN', 'SIM PUK'."""
        for line in self._cmd("AT+CPIN?"):
            if line.startswith("+CPIN:"):
                return line.split(":", 1)[1].strip()
        raise ModemError("Could not read SIM PIN status")

    def unlock_sim(self, pin: str) -> None:
        """Enter the SIM PIN if the SIM is waiting for one."""
        status = self.pin_status()
        if status == "READY":
            return
        if status == "SIM PIN":
            self._cmd(f'AT+CPIN="{pin}"', timeout=max(self.timeout, 10.0))
            time.sleep(1.0)
            if self.pin_status() != "READY":
                raise ModemError("SIM still locked after entering PIN")
        else:
            raise ModemError(f"SIM not ready and cannot auto-unlock (state: {status})")

    def signal_quality(self) -> int:
        """RSSI as reported by AT+CSQ (0-31, or 99 if unknown)."""
        for line in self._cmd("AT+CSQ"):
            if line.startswith("+CSQ:"):
                return int(line.split(":")[1].split(",")[0])
        raise ModemError("Could not read signal quality")

    def network_registered(self) -> bool:
        """True if registered to the home network or roaming (AT+CREG)."""
        for line in self._cmd("AT+CREG?"):
            if line.startswith("+CREG:"):
                return int(line.split(":")[1].split(",")[1]) in (1, 5)
        return False

    def wait_for_network(self, timeout: float = 60.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.network_registered():
                return
            time.sleep(2)
        raise ModemError("Modem did not register to the network in time")

    def get_smsc(self) -> str:
        """Return the SMS service centre number (AT+CSCA?)."""
        for line in self._cmd("AT+CSCA?"):
            if line.startswith("+CSCA:"):
                return line.split(":", 1)[1].split(",")[0].strip().strip('"')
        raise ModemError("Could not read SMSC")

    def set_smsc(self, number: str) -> None:
        """Set the SMS service centre number (AT+CSCA)."""
        number = pdu.normalize_number(number)
        toa = 145 if number.startswith("+") else 129
        self._cmd(f'AT+CSCA="{number}",{toa}')

    def modem_info(self) -> dict[str, str]:
        """Return manufacturer/model/firmware/IMEI where available."""
        def first(cmd: str) -> str:
            try:
                lines = self._cmd(cmd)
            except ModemError:
                return ""
            for l in lines:
                if l and not l.startswith("+CME"):
                    return l.split(":", 1)[-1].strip()
            return ""

        return {
            "manufacturer": first("AT+CGMI"),
            "model": first("AT+CGMM"),
            "firmware": first("AT+CGMR"),
            "imei": first("AT+CGSN"),
        }

    # --- sending -----------------------------------------------------------

    def send_sms(
        self, number: str, text: str, request_status: bool = False
    ) -> list[int]:
        """Send an SMS in PDU mode, splitting long messages into parts.

        If ``request_status`` is set, a delivery report is requested. Returns
        the message reference(s) (TP-MR) assigned by the modem — match these
        against :meth:`read_status_reports` to confirm delivery.
        """
        assert self._serial is not None, "modem not opened"
        ref = random.randint(0, 255)
        parts = pdu.encode_submit_parts(number, text, ref=ref,
                                        request_status=request_status)
        self._cmd("AT+CMGF=0")
        references: list[int] = []
        for pdu_hex, tpdu_len in parts:
            self._serial.reset_input_buffer()
            self._write(f"AT+CMGS={tpdu_len}\r")
            self._read_until_prompt(timeout=max(self.timeout, 10.0))
            self._write(pdu_hex + "\x1a")  # Ctrl-Z terminates the PDU
            lines = self._read_until_result(timeout=max(self.timeout, 30.0))
            if any(_is_error_line(l) for l in lines):
                raise ModemError(f"Sending failed: {lines!r}")
            for line in lines:
                if line.startswith("+CMGS:"):
                    references.append(int(line.split(":")[1].strip()))
        return references

    def send_ussd(self, code: str, timeout: float = 30.0) -> str:
        """Run a USSD code (e.g. '*123#' for balance) and return the response."""
        assert self._serial is not None, "modem not opened"
        self._cmd("AT+CMGF=1")  # USSD is independent of SMS mode; text mode is fine
        try:
            self._cmd('AT+CSCS="GSM"')
        except ModemError:
            pass
        self._serial.reset_input_buffer()
        # 1 = enable result presentation, 15 = default-alphabet DCS.
        self._write(f'AT+CUSD=1,"{code}",15\r')
        line = self._read_until_match("+CUSD:", timeout=timeout)
        # +CUSD: <m>[,"<str>"[,<dcs>]]
        body = line.split(":", 1)[1].strip()
        fields = body.split(",", 2)
        if len(fields) < 2:
            raise ModemError(f"USSD failed or no response: {line!r}")
        payload = fields[1].strip().strip('"')
        dcs = int(fields[2]) if len(fields) > 2 and fields[2].strip().isdigit() else 15
        self._cmd("AT+CUSD=2")  # cancel any pending USSD session
        return pdu.decode_ussd(payload, dcs)

    # --- receiving ---------------------------------------------------------

    def _list_pdus(self, only_unread: bool) -> list[tuple[int, str, str]]:
        """Return (index, status_code, pdu_hex) for every stored entry."""
        self._cmd("AT+CMGF=0")
        stat = 0 if only_unread else 4  # 0 = REC UNREAD, 4 = ALL
        lines = self._cmd(f"AT+CMGL={stat}", timeout=max(self.timeout, 15.0))
        out: list[tuple[int, str, str]] = []
        i = 0
        while i < len(lines):
            header = lines[i]
            if header.startswith("+CMGL:") and i + 1 < len(lines):
                meta = header[len("+CMGL:"):].split(",")
                try:
                    out.append((int(meta[0].strip()), meta[1].strip(),
                                lines[i + 1].strip()))
                except (ValueError, IndexError):
                    pass
                i += 2
            else:
                i += 1
        return out

    def _read_raw(self, only_unread: bool) -> list[tuple[int, str, pdu.IncomingSms]]:
        raw: list[tuple[int, str, pdu.IncomingSms]] = []
        for index, stat_code, pdu_hex in self._list_pdus(only_unread):
            try:
                if pdu.pdu_mti(pdu_hex) == pdu.MTI_STATUS_REPORT:
                    continue  # status reports are returned by read_status_reports()
                raw.append((index, stat_code, pdu.decode_deliver(pdu_hex)))
            except Exception as exc:  # skip unparseable PDUs, keep going
                log.warning("Skipping unparseable message: %s", exc)
        return raw

    def read_status_reports(self) -> list[pdu.StatusReport]:
        """Read any delivery (status) reports currently in storage."""
        reports: list[pdu.StatusReport] = []
        for _index, _stat, pdu_hex in self._list_pdus(only_unread=False):
            try:
                if pdu.pdu_mti(pdu_hex) == pdu.MTI_STATUS_REPORT:
                    reports.append(pdu.decode_status_report(pdu_hex))
            except Exception as exc:
                log.warning("Skipping unparseable status report: %s", exc)
        return reports

    @staticmethod
    def _reassemble(raw: list[tuple[int, str, pdu.IncomingSms]]) -> list[StoredSms]:
        result: list[StoredSms] = []
        groups: dict[tuple[str, int], list[tuple[int, str, pdu.IncomingSms]]] = {}
        for index, stat_code, inc in raw:
            if inc.ref is None:
                result.append(StoredSms(index, _status_text(stat_code),
                                        inc.sender, inc.timestamp, inc.text))
            else:
                groups.setdefault((inc.sender, inc.ref), []).append(
                    (index, stat_code, inc))

        for parts in groups.values():
            parts.sort(key=lambda p: (p[2].seq or 0))
            text = "".join(p[2].text for p in parts)
            indices = [p[0] for p in parts]
            statuses = [_status_text(p[1]) for p in parts]
            status = "REC UNREAD" if "REC UNREAD" in statuses else statuses[0]
            first = parts[0]
            result.append(StoredSms(first[0], status, first[2].sender,
                                    first[2].timestamp, text, all_indices=indices))

        result.sort(key=lambda s: s.index)
        return result

    def read_all_sms(self, only_unread: bool = False) -> list[StoredSms]:
        """Read messages from storage; multipart messages are reassembled."""
        return self._reassemble(self._read_raw(only_unread))

    def delete_sms(self, index: int) -> None:
        self._cmd(f"AT+CMGD={index}")

    def delete(self, sms: StoredSms) -> None:
        """Delete every part of a (possibly multipart) message."""
        for index in sms.all_indices:
            self.delete_sms(index)

    def delete_all_sms(self) -> None:
        """Delete every message in storage (AT+CMGD with delflag=4)."""
        self._cmd("AT+CMGD=1,4")

    def wait_for_sms(
        self, poll_interval: float = 5.0, timeout: float | None = None
    ) -> list[StoredSms]:
        """Poll storage until at least one unread message arrives.

        ``timeout=None`` waits forever. Returns the new (unread) messages.
        """
        deadline = None if timeout is None else time.time() + timeout
        while True:
            new = self.read_all_sms(only_unread=True)
            if new:
                return new
            if deadline is not None and time.time() >= deadline:
                return []
            time.sleep(poll_interval)

    def listen(
        self,
        callback: Callable[[StoredSms], None],
        delete_after: bool = True,
        poll_interval: float = 10.0,
    ) -> None:
        """Continuously deliver incoming messages to ``callback``.

        Uses the modem's unsolicited +CMTI notifications for low latency and
        also polls every ``poll_interval`` seconds as a safety net. Handled
        messages are deleted by default to avoid duplicates. Runs until
        interrupted (e.g. KeyboardInterrupt).
        """
        assert self._serial is not None, "modem not opened"
        self._cmd("AT+CMGF=0")
        try:
            # mode=2 (forward URCs), mt=1 (store + notify with +CMTI).
            self._cmd("AT+CNMI=2,1,0,0,0")
        except ModemError:
            log.info("AT+CNMI not supported; relying on polling only")

        self._serial.timeout = min(poll_interval, 2.0)
        last_poll = 0.0
        while True:
            raw = self._serial.readline()
            urc = raw.decode("utf-8", errors="replace").strip() if raw else ""
            triggered = urc.startswith("+CMTI") or urc.startswith("+CMT")
            if triggered or (time.time() - last_poll) >= poll_interval:
                last_poll = time.time()
                for sms in self.read_all_sms(only_unread=True):
                    callback(sms)
                    if delete_after:
                        self.delete(sms)


def _status_text(code: str) -> str:
    mapping = {
        "0": "REC UNREAD",
        "1": "REC READ",
        "2": "STO UNSENT",
        "3": "STO SENT",
        "4": "ALL",
    }
    return mapping.get(code.strip().strip('"'), code)

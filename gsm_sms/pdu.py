"""PDU encoding/decoding for SMS (3GPP TS 23.040 / 23.038).

Implements the subset of the SMS PDU format needed to send (SMS-SUBMIT) and
receive (SMS-DELIVER) text messages, including:

- GSM 7-bit default alphabet (with the extension table) and UCS2 (UTF-16BE),
  so Persian/Arabic and emoji work correctly.
- Concatenated (multipart) messages via a User Data Header (UDH), so messages
  longer than a single SMS are split on send and reassembled on receive.
- Correct SCTS timestamp (including timezone) decoding.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


# --- GSM 7-bit default alphabet (3GPP TS 23.038) ---------------------------

_GSM7_BASIC = (
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)

_GSM7_EXT = {
    "\f": 0x0A,
    "^": 0x14,
    "{": 0x28,
    "}": 0x29,
    "\\": 0x2F,
    "[": 0x3C,
    "~": 0x3D,
    "]": 0x3E,
    "|": 0x40,
    "€": 0x65,
}

_GSM7_BASIC_REV = {c: i for i, c in enumerate(_GSM7_BASIC)}
_GSM7_EXT_REV = {v: k for k, v in _GSM7_EXT.items()}

# Single-message / per-part payload limits.
GSM7_SINGLE_SEPTETS = 160
GSM7_MULTIPART_SEPTETS = 153  # 7 septets consumed by the 6-octet UDH
UCS2_SINGLE_OCTETS = 140
UCS2_MULTIPART_OCTETS = 134  # 6 octets consumed by the UDH


def can_encode_gsm7(text: str) -> bool:
    """True if every character fits in the GSM 7-bit alphabet (+ extensions)."""
    return all(ch in _GSM7_BASIC_REV or ch in _GSM7_EXT for ch in text)


def _gsm7_septet_cost(ch: str) -> int:
    return 2 if ch in _GSM7_EXT else 1


def _gsm7_to_septets(text: str) -> list[int]:
    septets: list[int] = []
    for ch in text:
        if ch in _GSM7_BASIC_REV:
            septets.append(_GSM7_BASIC_REV[ch])
        elif ch in _GSM7_EXT:
            septets.append(0x1B)
            septets.append(_GSM7_EXT[ch])
        else:
            raise ValueError(f"Character {ch!r} is not GSM-7 encodable")
    return septets


def _septets_to_text(septets: list[int]) -> str:
    out: list[str] = []
    i = 0
    while i < len(septets):
        s = septets[i]
        if s == 0x1B and i + 1 < len(septets):
            i += 1
            out.append(_GSM7_EXT_REV.get(septets[i], "?"))
        else:
            out.append(_GSM7_BASIC[s] if s < len(_GSM7_BASIC) else "?")
        i += 1
    return "".join(out)


def _pack_7bit(septets: list[int], udh: bytes = b"") -> tuple[bytes, int]:
    """Pack septets into octets, optionally after a byte-aligned UDH.

    Returns (user_data_octets, udl) where ``udl`` is the user-data length in
    *septets* (including the septets occupied by the header + fill bits).
    """
    out = bytearray(udh)
    if udh:
        udh_bits = len(udh) * 8
        fill = (7 - (udh_bits % 7)) % 7
        header_septets = (udh_bits + fill) // 7
    else:
        fill = 0
        header_septets = 0

    bit_buffer = 0
    bits = fill  # leading fill bits keep the text aligned to a septet boundary
    body = bytearray()
    for s in septets:
        bit_buffer |= (s & 0x7F) << bits
        bits += 7
        while bits >= 8:
            body.append(bit_buffer & 0xFF)
            bit_buffer >>= 8
            bits -= 8
    if bits > 0:
        body.append(bit_buffer & 0xFF)

    out += body
    return bytes(out), header_septets + len(septets)


def _unpack_7bit(data: bytes, septet_count: int, skip_bits: int = 0) -> list[int]:
    """Unpack ``septet_count`` septets from octets, discarding ``skip_bits``
    leading fill bits first (used when a UDH precedes the text)."""
    septets: list[int] = []
    bit_buffer = 0
    bits = 0
    skip = skip_bits
    for byte in data:
        bit_buffer |= byte << bits
        bits += 8
        if skip:
            drop = min(skip, bits)
            bit_buffer >>= drop
            bits -= drop
            skip -= drop
        while bits >= 7 and len(septets) < septet_count:
            septets.append(bit_buffer & 0x7F)
            bit_buffer >>= 7
            bits -= 7
    return septets


# --- Phone number (semi-octet) encoding ------------------------------------

def normalize_number(number: str) -> str:
    """Strip spaces/dashes/parentheses, keeping an optional leading '+'."""
    number = number.strip()
    plus = number.startswith("+")
    digits = re.sub(r"\D", "", number)
    if not digits:
        raise ValueError(f"Invalid phone number: {number!r}")
    return ("+" if plus else "") + digits


def _encode_number(number: str) -> tuple[int, int, str]:
    """Return (address_length_in_digits, type_of_address, swapped_hex_digits)."""
    number = normalize_number(number)
    international = number.startswith("+")
    digits = number.lstrip("+")
    toa = 0x91 if international else 0x81  # international vs national/unknown
    addr_len = len(digits)
    if len(digits) % 2:
        digits += "F"
    swapped = "".join(digits[i + 1] + digits[i] for i in range(0, len(digits), 2))
    return addr_len, toa, swapped


def _decode_number(addr_len: int, toa: int, swapped_hex: str) -> str:
    digits = "".join(
        swapped_hex[i + 1] + swapped_hex[i] for i in range(0, len(swapped_hex), 2)
    )
    digits = re.sub(r"[Ff]", "", digits)[:addr_len]
    if (toa & 0x70) == 0x10:  # international number type
        digits = "+" + digits
    return digits


# --- SMS-SUBMIT (sending) --------------------------------------------------

def _build_submit(
    number: str,
    text: str,
    use_ucs2: bool,
    udh: bytes | None,
    request_status: bool = False,
) -> tuple[str, int]:
    smsc = "00"  # use the SMSC stored on the SIM
    first_octet = 0x11 | (0x40 if udh else 0x00)  # SUBMIT, rel. VP, UDHI if UDH
    if request_status:
        first_octet |= 0x20  # TP-SRR: request a status (delivery) report
    tp_mr = 0x00
    addr_len, toa, swapped = _encode_number(number)
    tp_pid = 0x00
    tp_vp = 0xAA  # relative validity ~4 days

    if use_ucs2:
        dcs = 0x08
        body = text.encode("utf-16-be")
        ud = (udh or b"") + body
        udl = len(ud)
        ud_hex = ud.hex().upper()
    else:
        dcs = 0x00
        septets = _gsm7_to_septets(text)
        ud_octets, udl = _pack_7bit(septets, udh or b"")
        ud_hex = ud_octets.hex().upper()

    tpdu = bytearray([first_octet, tp_mr, addr_len, toa])
    tpdu += bytes.fromhex(swapped)
    tpdu += bytes([tp_pid, dcs, tp_vp, udl])
    tpdu_hex = tpdu.hex().upper() + ud_hex
    return smsc + tpdu_hex, len(tpdu_hex) // 2


def encode_submit(number: str, text: str, request_status: bool = False) -> tuple[str, int]:
    """Encode a single SMS-SUBMIT PDU (no concatenation).

    Returns (pdu_hex, tpdu_length) where tpdu_length is the octet count
    excluding the SMSC field — the value AT+CMGS expects. Use
    :func:`encode_submit_parts` for messages that may exceed one SMS.
    """
    use_ucs2 = not can_encode_gsm7(text)
    return _build_submit(number, text, use_ucs2, udh=None, request_status=request_status)


def _split_gsm7(text: str, budget_septets: int) -> list[str]:
    parts: list[str] = []
    cur = ""
    cur_cost = 0
    for ch in text:
        cost = _gsm7_septet_cost(ch)
        if cur_cost + cost > budget_septets:
            parts.append(cur)
            cur, cur_cost = ch, cost
        else:
            cur += ch
            cur_cost += cost
    if cur or not parts:
        parts.append(cur)
    return parts


def _split_ucs2(text: str, budget_octets: int) -> list[str]:
    parts: list[str] = []
    cur = ""
    cur_cost = 0
    for ch in text:
        cost = len(ch.encode("utf-16-be"))  # surrogate pairs (emoji) -> 4
        if cur_cost + cost > budget_octets:
            parts.append(cur)
            cur, cur_cost = ch, cost
        else:
            cur += ch
            cur_cost += cost
    if cur or not parts:
        parts.append(cur)
    return parts


def encode_submit_parts(
    number: str, text: str, ref: int = 0, request_status: bool = False
) -> list[tuple[str, int]]:
    """Encode an SMS as one or more SMS-SUBMIT PDUs, splitting long messages.

    ``ref`` is the concatenation reference number (0-255) shared by the parts
    of one multipart message. If ``request_status`` is set, a delivery (status)
    report is requested for each part. Returns a list of (pdu_hex, tpdu_length).
    """
    use_ucs2 = not can_encode_gsm7(text)

    if use_ucs2:
        fits_single = len(text.encode("utf-16-be")) <= UCS2_SINGLE_OCTETS
        chunks = None if fits_single else _split_ucs2(text, UCS2_MULTIPART_OCTETS)
    else:
        fits_single = len(_gsm7_to_septets(text)) <= GSM7_SINGLE_SEPTETS
        chunks = None if fits_single else _split_gsm7(text, GSM7_MULTIPART_SEPTETS)

    if chunks is None:
        return [_build_submit(number, text, use_ucs2, udh=None,
                              request_status=request_status)]

    total = len(chunks)
    parts: list[tuple[str, int]] = []
    for seq, chunk in enumerate(chunks, start=1):
        # UDH: concatenated short messages, 8-bit reference.
        udh = bytes([0x05, 0x00, 0x03, ref & 0xFF, total, seq])
        parts.append(_build_submit(number, chunk, use_ucs2, udh=udh,
                                   request_status=request_status))
    return parts


# --- SMS-DELIVER (receiving) -----------------------------------------------

@dataclass
class IncomingSms:
    sender: str
    timestamp: str  # e.g. "2026-06-13 10:20:30 +0330"
    text: str
    ref: int | None = None    # concatenation reference (None if single)
    total: int | None = None  # total parts
    seq: int | None = None     # this part's index (1-based)


def _decode_scts(octets: bytes) -> str:
    """Decode the 7-octet TP-SCTS (semi-octet swapped BCD)."""
    def digits(b: int) -> int:
        return (b & 0x0F) * 10 + ((b >> 4) & 0x0F)

    yy, mm, dd, hh, mi, ss = (digits(octets[i]) for i in range(6))

    tz = octets[6]
    first = tz & 0x0F  # low nibble holds the first digit + sign bit (bit 3)
    second = (tz >> 4) & 0x0F
    sign = "-" if (first & 0x08) else "+"
    quarters = (first & 0x07) * 10 + second
    offset_min = quarters * 15
    return (
        f"20{yy:02d}-{mm:02d}-{dd:02d} {hh:02d}:{mi:02d}:{ss:02d} "
        f"{sign}{offset_min // 60:02d}{offset_min % 60:02d}"
    )


def _parse_concat(header: bytes) -> tuple[int | None, int | None, int | None]:
    """Extract (ref, total, seq) from UDH information elements, if present."""
    i = 0
    while i + 1 < len(header):
        iei = header[i]
        iedl = header[i + 1]
        ied = header[i + 2:i + 2 + iedl]
        if iei == 0x00 and iedl == 3:  # 8-bit reference
            return ied[0], ied[1], ied[2]
        if iei == 0x08 and iedl == 4:  # 16-bit reference
            return (ied[0] << 8) | ied[1], ied[2], ied[3]
        i += 2 + iedl
    return None, None, None


def decode_deliver(pdu_hex: str) -> IncomingSms:
    """Parse an SMS-DELIVER PDU (as returned by AT+CMGL/AT+CMGR in PDU mode)."""
    data = bytes.fromhex(pdu_hex.strip())
    idx = 0

    smsc_len = data[idx]
    idx += 1 + smsc_len  # skip SMSC info

    first_octet = data[idx]
    idx += 1
    udhi = bool(first_octet & 0x40)

    oa_len = data[idx]  # length in digits
    idx += 1
    oa_toa = data[idx]
    idx += 1
    oa_octets = (oa_len + 1) // 2
    oa_swapped = data[idx:idx + oa_octets].hex().upper()
    idx += oa_octets
    sender = _decode_number(oa_len, oa_toa, oa_swapped)

    idx += 1  # TP-PID
    dcs = data[idx]
    idx += 1

    scts = _decode_scts(data[idx:idx + 7])
    idx += 7

    udl = data[idx]
    idx += 1
    ud = data[idx:]

    ref = total = seq = None
    udh_octets = 0
    if udhi:
        udhl = ud[0]
        udh_octets = udhl + 1
        ref, total, seq = _parse_concat(ud[1:udh_octets])

    encoding = dcs & 0x0C
    if encoding == 0x08:  # UCS2
        text = ud[udh_octets:udl].decode("utf-16-be", errors="replace")
    elif encoding == 0x00:  # GSM-7
        if udhi:
            fill = (7 - ((udh_octets * 8) % 7)) % 7
            header_septets = (udh_octets * 8 + fill) // 7
            septets = _unpack_7bit(ud[udh_octets:], udl - header_septets, skip_bits=fill)
        else:
            septets = _unpack_7bit(ud, udl)
        text = _septets_to_text(septets)
    else:  # 8-bit data
        text = ud[udh_octets:udl].decode("latin-1", errors="replace")

    return IncomingSms(sender=sender, timestamp=scts, text=text,
                       ref=ref, total=total, seq=seq)


# --- PDU type discrimination -----------------------------------------------

# TP-MTI values (in the deliver/receive direction).
MTI_DELIVER = 0
MTI_STATUS_REPORT = 2


def pdu_mti(pdu_hex: str) -> int:
    """Return the TP-MTI of a received PDU (skipping the SMSC field)."""
    data = bytes.fromhex(pdu_hex.strip())
    smsc_len = data[0]
    return data[1 + smsc_len] & 0x03


# --- SMS-STATUS-REPORT (delivery report) -----------------------------------

@dataclass
class StatusReport:
    reference: int        # TP-MR this report refers to (matches AT+CMGS reply)
    recipient: str        # the number the original message was sent to
    sent_time: str        # SCTS — when the SC received the original message
    discharge_time: str   # when the message reached its final state
    status: int           # raw TP-STATUS byte
    delivered: bool       # True if the message was delivered successfully
    status_text: str      # human-readable description


def _status_report_text(status: int) -> tuple[bool, str]:
    if status == 0x00:
        return True, "delivered"
    if status in (0x01, 0x02, 0x03):
        return True, "delivered (forwarded/replaced)"
    if 0x20 <= status <= 0x2F:
        return False, "temporary error, retrying"
    if 0x40 <= status <= 0x4F:
        return False, "permanent error"
    if 0x60 <= status <= 0x6F:
        return False, "temporary error, no more retries"
    return False, f"unknown status 0x{status:02X}"


def decode_status_report(pdu_hex: str) -> StatusReport:
    """Parse an SMS-STATUS-REPORT PDU (TP-MTI = 10)."""
    data = bytes.fromhex(pdu_hex.strip())
    idx = 0
    smsc_len = data[idx]
    idx += 1 + smsc_len

    idx += 1  # first octet (MTI = status report)
    reference = data[idx]
    idx += 1

    ra_len = data[idx]
    idx += 1
    ra_toa = data[idx]
    idx += 1
    ra_octets = (ra_len + 1) // 2
    ra_swapped = data[idx:idx + ra_octets].hex().upper()
    idx += ra_octets
    recipient = _decode_number(ra_len, ra_toa, ra_swapped)

    scts = _decode_scts(data[idx:idx + 7])
    idx += 7
    discharge = _decode_scts(data[idx:idx + 7])
    idx += 7

    status = data[idx]
    delivered, text = _status_report_text(status)
    return StatusReport(reference, recipient, scts, discharge, status, delivered, text)


# --- USSD (e.g. balance / top-up codes like *123#) -------------------------

def decode_ussd(data: str, dcs: int) -> str:
    """Decode a +CUSD response payload according to its data coding scheme.

    USSD uses the CBS data-coding scheme (TS 23.038 §5), not the SMS DCS:
    in the "general data coding" groups (high nibble 0x4-0x7) bits 3-2 select
    the alphabet; otherwise the default GSM 7-bit alphabet applies.
    """
    is_hex = bool(data) and len(data) % 2 == 0 and all(
        c in "0123456789abcdefABCDEF" for c in data
    )
    if not is_hex:
        return data  # modem returned plain text (AT+CSCS dependent)

    raw = bytes.fromhex(data)
    if 0x40 <= (dcs & 0xF0) <= 0x70:  # general data coding groups
        alphabet = dcs & 0x0C
        if alphabet == 0x08:
            return raw.decode("utf-16-be", errors="replace")
        if alphabet == 0x04:
            return raw.decode("latin-1", errors="replace")
        # alphabet == 0x00 -> fall through to GSM 7-bit

    septet_count = (len(raw) * 8) // 7
    septets = _unpack_7bit(raw, septet_count)
    return _septets_to_text(septets).rstrip("\r").rstrip("@")

"""PDU encoding/decoding for SMS.

Implements the subset of the GSM 03.40 / 3GPP TS 23.040 PDU format needed to
send (SMS-SUBMIT) and receive (SMS-DELIVER) text messages, including full
Unicode support (UCS2) so Persian/Arabic and emoji work correctly.

References:
- 3GPP TS 23.040 (SMS PDU)
- 3GPP TS 23.038 (GSM 7-bit default alphabet, DCS)
"""

from __future__ import annotations

from dataclasses import dataclass


# --- GSM 7-bit default alphabet (3GPP TS 23.038) ---------------------------

# Basic character set. Index = 7-bit code.
_GSM7_BASIC = (
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)

# Extension table: accessed via the ESC (0x1b) prefix.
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


def can_encode_gsm7(text: str) -> bool:
    """True if every character fits in the GSM 7-bit alphabet (+ extensions)."""
    for ch in text:
        if ch not in _GSM7_BASIC_REV and ch not in _GSM7_EXT:
            return False
    return True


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


def _pack_septets(septets: list[int]) -> bytes:
    """Pack 7-bit septets into 8-bit octets (GSM default-alphabet packing)."""
    out = bytearray()
    bit_buffer = 0
    bits = 0
    for s in septets:
        bit_buffer |= (s & 0x7F) << bits
        bits += 7
        while bits >= 8:
            out.append(bit_buffer & 0xFF)
            bit_buffer >>= 8
            bits -= 8
    if bits > 0:
        out.append(bit_buffer & 0xFF)
    return bytes(out)


def _unpack_septets(data: bytes, septet_count: int) -> list[int]:
    septets: list[int] = []
    bit_buffer = 0
    bits = 0
    for byte in data:
        bit_buffer |= byte << bits
        bits += 8
        while bits >= 7 and len(septets) < septet_count:
            septets.append(bit_buffer & 0x7F)
            bit_buffer >>= 7
            bits -= 7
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


# --- Phone number (semi-octet) encoding ------------------------------------

def _encode_number(number: str) -> tuple[int, int, str]:
    """Return (address_length, type_of_address, swapped_hex_digits)."""
    international = number.startswith("+")
    digits = number.lstrip("+")
    toa = 0x91 if international else 0x81  # 0x91 = international, 0x81 = national
    addr_len = len(digits)
    if len(digits) % 2:
        digits += "F"
    swapped = "".join(digits[i + 1] + digits[i] for i in range(0, len(digits), 2))
    return addr_len, toa, swapped


def _decode_number(addr_len: int, toa: int, swapped_hex: str) -> str:
    digits = "".join(
        swapped_hex[i + 1] + swapped_hex[i] for i in range(0, len(swapped_hex), 2)
    )
    digits = digits.replace("F", "").replace("f", "")
    digits = digits[:addr_len]
    if (toa & 0x70) == 0x10:  # international number
        digits = "+" + digits
    return digits


# --- SMS-SUBMIT (sending) --------------------------------------------------

def encode_submit(number: str, text: str) -> tuple[str, int]:
    """Build an SMS-SUBMIT PDU.

    Returns (pdu_hex, tpdu_length). ``tpdu_length`` is the number of octets in
    the PDU *excluding* the SMSC field — this is the value AT+CMGS expects.
    """
    # SMSC length 00 -> use the SMSC stored on the SIM.
    smsc = "00"

    first_octet = 0x11  # SMS-SUBMIT, validity period in relative format
    tp_mr = 0x00
    addr_len, toa, swapped = _encode_number(number)

    use_ucs2 = not can_encode_gsm7(text)
    if use_ucs2:
        dcs = 0x08
        ud = text.encode("utf-16-be")
        udl = len(ud)  # length in octets for UCS2
        ud_hex = ud.hex().upper()
    else:
        dcs = 0x00
        septets = _gsm7_to_septets(text)
        udl = len(septets)  # length in septets for GSM-7
        ud_hex = _pack_septets(septets).hex().upper()

    tp_pid = 0x00
    tp_vp = 0xAA  # relative validity ~ 4 days

    tpdu = bytearray()
    tpdu.append(first_octet)
    tpdu.append(tp_mr)
    tpdu.append(addr_len)
    tpdu.append(toa)
    tpdu += bytes.fromhex(swapped)
    tpdu.append(tp_pid)
    tpdu.append(dcs)
    tpdu.append(tp_vp)
    tpdu.append(udl)

    tpdu_hex = tpdu.hex().upper() + ud_hex
    pdu_hex = smsc + tpdu_hex
    tpdu_len = len(tpdu_hex) // 2
    return pdu_hex, tpdu_len


# --- SMS-DELIVER (receiving) -----------------------------------------------

@dataclass
class IncomingSms:
    sender: str
    timestamp: str  # raw SCTS, e.g. "2026-06-13 10:20:30 +0330"
    text: str


def _decode_scts(octets: bytes) -> str:
    def swap(b: int) -> str:
        return f"{b & 0x0F}{(b >> 4) & 0x0F}"

    yy, mm, dd, hh, mi, ss = (swap(octets[i]) for i in range(6))
    tz_byte = octets[6]
    # The sign of the timezone is the top bit of the swapped value.
    tz_swapped = ((tz_byte & 0x0F) << 4) | ((tz_byte >> 4) & 0x0F)
    sign = "-" if (tz_swapped & 0x80) else "+"
    quarters = tz_swapped & 0x7F
    # BCD: undo by reading the original swapped nibbles minus sign bit.
    tz_val = ((tz_byte & 0x07) * 10) + ((tz_byte >> 4) & 0x0F)
    offset_minutes = tz_val * 15
    return (
        f"20{yy}-{mm}-{dd} {hh}:{mi}:{ss} "
        f"{sign}{offset_minutes // 60:02d}{offset_minutes % 60:02d}"
    )


def decode_deliver(pdu_hex: str) -> IncomingSms:
    """Parse an SMS-DELIVER PDU (as returned by AT+CMGL/AT+CMGR in PDU mode)."""
    data = bytes.fromhex(pdu_hex.strip())
    idx = 0

    smsc_len = data[idx]
    idx += 1
    idx += smsc_len  # skip SMSC info

    first_octet = data[idx]
    idx += 1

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

    if (dcs & 0x0C) == 0x08:  # UCS2
        text = ud[:udl].decode("utf-16-be", errors="replace")
    elif (dcs & 0x0C) == 0x00:  # GSM-7
        septets = _unpack_septets(ud, udl)
        text = _septets_to_text(septets)
    else:  # 8-bit data
        text = ud[:udl].decode("latin-1", errors="replace")

    return IncomingSms(sender=sender, timestamp=scts, text=text)

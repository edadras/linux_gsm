"""Tests for the PDU encoder/decoder. These run without any hardware."""

from gsm_sms import pdu
from gsm_sms.modem import GsmModem, _status_text


# --- helpers ---------------------------------------------------------------

def _make_deliver(sender: str, text: str, use_ucs2: bool, udh: bytes = b"") -> str:
    """Build an SMS-DELIVER PDU for decoder tests."""
    first = 0x04 | (0x40 if udh else 0x00)
    addr_len, toa, swapped = pdu._encode_number(sender)
    scts = "62016131214480"  # arbitrary valid SCTS
    if use_ucs2:
        dcs = 0x08
        body = (udh + text.encode("utf-16-be"))
        udl = len(body)
        ud_hex = body.hex().upper()
    else:
        dcs = 0x00
        septets = pdu._gsm7_to_septets(text)
        ud_octets, udl = pdu._pack_7bit(septets, udh)
        ud_hex = ud_octets.hex().upper()
    head = bytearray([0x00, first, addr_len, toa]) + bytes.fromhex(swapped)
    head += bytes([0x00, dcs])
    return head.hex().upper() + scts + f"{udl:02X}" + ud_hex


# --- GSM-7 / UCS2 basics ---------------------------------------------------

def test_gsm7_detection():
    assert pdu.can_encode_gsm7("Hello World 123")
    assert pdu.can_encode_gsm7("Price: 10€")
    assert not pdu.can_encode_gsm7("سلام")


def test_septet_pack_roundtrip():
    text = "hello"
    septets = pdu._gsm7_to_septets(text)
    packed, udl = pdu._pack_7bit(septets)
    assert udl == len(septets)
    unpacked = pdu._unpack_7bit(packed, len(septets))
    assert pdu._septets_to_text(unpacked) == text


def test_encode_submit_gsm7():
    pdu_hex, tpdu_len = pdu.encode_submit("+1234567890", "hellohello")
    assert pdu_hex.startswith("0011000A91")  # SMSC=0, SUBMIT, MR=0, len=10, intl
    assert tpdu_len == (len(pdu_hex) - 2) // 2


def test_encode_submit_unicode_uses_ucs2():
    pdu_hex, _ = pdu.encode_submit("+989120000000", "سلام")
    assert "0633064406270645" in pdu_hex  # UTF-16BE for س ل ا م


def test_number_swap_roundtrip():
    addr_len, toa, swapped = pdu._encode_number("+98 912-123 4567")
    assert pdu._decode_number(addr_len, toa, swapped) == "+989121234567"


def test_normalize_number():
    assert pdu.normalize_number(" +98 (912) 123-4567 ") == "+989121234567"


# --- single-part decode ----------------------------------------------------

def test_decode_deliver_gsm7():
    deliver = _make_deliver("+1234567890", "hellohello", use_ucs2=False)
    msg = pdu.decode_deliver(deliver)
    assert msg.sender == "+1234567890"
    assert msg.text == "hellohello"
    assert msg.ref is None


def test_decode_deliver_ucs2():
    deliver = _make_deliver("+1234567890", "سلام دنیا", use_ucs2=True)
    msg = pdu.decode_deliver(deliver)
    assert msg.text == "سلام دنیا"


def test_decode_scts_timezone():
    msg = pdu.decode_deliver(_make_deliver("+1", "x", use_ucs2=False))
    # SCTS "62016131214480" -> 2026-10-16 13:12:44, tz octet 0x80 -> +0200.
    assert msg.timestamp == "2026-10-16 13:12:44 +0200"


# --- multipart (concatenated) ----------------------------------------------

def test_long_gsm7_is_split():
    text = "A" * 400  # > 160 septets
    parts = pdu.encode_submit_parts("+1234567890", text, ref=42)
    assert len(parts) == 3  # 153 + 153 + 94
    for pdu_hex, _ in parts:
        # First octet 0x51 = SUBMIT with UDHI set.
        assert pdu_hex[2:4] == "51"


def test_long_ucs2_is_split():
    text = "ت" * 200  # > 70 UCS2 chars
    parts = pdu.encode_submit_parts("+989120000000", text, ref=7)
    assert len(parts) == 3  # 67 + 67 + 66


def test_multipart_roundtrip_gsm7():
    text = "".join(chr(ord("a") + i % 26) for i in range(400))
    parts = pdu.encode_submit_parts("+1234567890", text, ref=99)
    # Re-encode each SUBMIT body as a DELIVER and decode/reassemble.
    decoded = []
    total = len(parts)
    for seq in range(1, total + 1):
        chunk = pdu._split_gsm7(text, pdu.GSM7_MULTIPART_SEPTETS)[seq - 1]
        udh = bytes([0x05, 0x00, 0x03, 99, total, seq])
        deliver = _make_deliver("+1234567890", chunk, use_ucs2=False, udh=udh)
        decoded.append(pdu.decode_deliver(deliver))
    assert all(d.ref == 99 and d.total == total for d in decoded)
    assert "".join(d.text for d in sorted(decoded, key=lambda d: d.seq)) == text


def test_multipart_roundtrip_ucs2():
    text = "پیام طولانی فارسی " * 12
    total_parts = pdu.encode_submit_parts("+98912", text, ref=5)
    total = len(total_parts)
    chunks = pdu._split_ucs2(text, pdu.UCS2_MULTIPART_OCTETS)
    decoded = []
    for seq, chunk in enumerate(chunks, start=1):
        udh = bytes([0x05, 0x00, 0x03, 5, total, seq])
        deliver = _make_deliver("+98912", chunk, use_ucs2=True, udh=udh)
        decoded.append(pdu.decode_deliver(deliver))
    assert "".join(d.text for d in sorted(decoded, key=lambda d: d.seq)) == text


# --- reassembly logic (no hardware) ----------------------------------------

def test_reassemble_groups_multipart():
    raw = [
        (1, "1", pdu.IncomingSms("+98912", "t", "world", ref=9, total=2, seq=2)),
        (0, "1", pdu.IncomingSms("+98912", "t", "hello ", ref=9, total=2, seq=1)),
        (2, "0", pdu.IncomingSms("+5", "t", "single", ref=None)),
    ]
    result = GsmModem._reassemble(raw)
    assert len(result) == 2
    combined = next(s for s in result if s.sender == "+98912")
    assert combined.text == "hello world"
    assert combined.all_indices == [0, 1]


def test_status_text():
    assert _status_text("0") == "REC UNREAD"
    assert _status_text('"1"') == "REC READ"


# --- delivery report / status report ---------------------------------------

def test_submit_status_request_sets_srr():
    plain, _ = pdu.encode_submit("+1234567890", "hi")
    with_sr, _ = pdu.encode_submit("+1234567890", "hi", request_status=True)
    assert plain[2:4] == "11"      # first octet without SRR
    assert with_sr[2:4] == "31"    # 0x11 | 0x20 (TP-SRR)


def test_pdu_mti_discriminates():
    deliver = _make_deliver("+1", "hi", use_ucs2=False)
    assert pdu.pdu_mti(deliver) == pdu.MTI_DELIVER
    # Build a minimal STATUS-REPORT: SMSC=00, first=02, MR=2A, RA=+1, SCTS, DT, status.
    report = "0006" + "2A" + "0191" + "F1" + "62016131214480" + "62016131214480" + "00"
    assert pdu.pdu_mti(report) == pdu.MTI_STATUS_REPORT


def test_decode_status_report_delivered():
    report = "0006" + "2A" + "0A91" + "2143658709" + "62016131214480" \
        + "62016131214480" + "00"
    sr = pdu.decode_status_report(report)
    assert sr.reference == 0x2A
    assert sr.recipient == "+1234567890"
    assert sr.delivered is True
    assert sr.status_text == "delivered"


def test_decode_status_report_failure():
    report = "0006" + "01" + "0A91" + "2143658709" + "62016131214480" \
        + "62016131214480" + "41"  # status 0x41 -> permanent error
    sr = pdu.decode_status_report(report)
    assert sr.delivered is False
    assert "permanent" in sr.status_text


# --- USSD decoding ----------------------------------------------------------

def test_decode_ussd_gsm7_packed():
    # "Hi" packed as GSM-7: H=0x48, i=0x69 -> packed bytes "C834".
    septets = pdu._gsm7_to_septets("Hi")
    packed, _ = pdu._pack_7bit(septets)
    assert pdu.decode_ussd(packed.hex().upper(), 15) == "Hi"


def test_decode_ussd_ucs2():
    text = "موجودی شما"
    assert pdu.decode_ussd(text.encode("utf-16-be").hex().upper(), 0x48) == text


def test_decode_ussd_plain_text():
    assert pdu.decode_ussd("Your balance is 5.00", 0) == "Your balance is 5.00"

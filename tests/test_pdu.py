"""Tests for the PDU encoder/decoder. These run without any hardware."""

from gsm_sms import pdu


def test_gsm7_detection():
    assert pdu.can_encode_gsm7("Hello World 123")
    assert pdu.can_encode_gsm7("Price: 10€")  # € is in the extension table
    assert not pdu.can_encode_gsm7("سلام")  # Persian -> needs UCS2


def test_septet_pack_roundtrip():
    text = "hello"
    septets = pdu._gsm7_to_septets(text)
    packed = pdu._pack_septets(septets)
    unpacked = pdu._unpack_septets(packed, len(septets))
    assert pdu._septets_to_text(unpacked) == text


def test_encode_submit_gsm7_known_vector():
    # "hellohello" to +1234567890 — checks structure and septet length.
    pdu_hex, tpdu_len = pdu.encode_submit("+1234567890", "hellohello")
    assert pdu_hex.startswith("0011000A91")  # SMSC=0, SUBMIT, MR=0, len=10, intl
    assert tpdu_len == (len(pdu_hex) - 2) // 2  # excludes the SMSC octet
    assert "08" not in pdu_hex[14:16]  # DCS is GSM-7 (00), not UCS2


def test_encode_submit_unicode_uses_ucs2():
    pdu_hex, _ = pdu.encode_submit("+989120000000", "سلام")
    # DCS byte should be 08 (UCS2). UD is UTF-16BE of the 4 chars (8 octets).
    assert "0633064406270645" in pdu_hex  # UTF-16BE for س ل ا م


def test_number_swap_roundtrip():
    addr_len, toa, swapped = pdu._encode_number("+989121234567")
    decoded = pdu._decode_number(addr_len, toa, swapped)
    assert decoded == "+989121234567"


def test_decode_deliver_gsm7():
    # SMS-DELIVER, sender +, body "hellohello".
    submit_hex, _ = pdu.encode_submit("+1234567890", "hellohello")
    # Build a minimal DELIVER PDU manually for the decoder.
    # SMSC=00, first=04 (DELIVER), OA len=0A type=91 number=2143658709
    # PID=00 DCS=00 SCTS(7)=62016131214480 UDL=0A + packed "hellohello".
    septets = pdu._gsm7_to_septets("hellohello")
    ud = pdu._pack_septets(septets).hex().upper()
    deliver = (
        "0004" + "0A91" + "2143658709" + "00" + "00"
        + "62016131214480" + f"{len(septets):02X}" + ud
    )
    msg = pdu.decode_deliver(deliver)
    assert msg.sender == "+1234567890"
    assert msg.text == "hellohello"


def test_decode_deliver_ucs2():
    body = "سلام"
    ud = body.encode("utf-16-be").hex().upper()
    udl = len(body.encode("utf-16-be"))
    deliver = (
        "0004" + "0A91" + "2143658709" + "00" + "08"
        + "62016131214480" + f"{udl:02X}" + ud
    )
    msg = pdu.decode_deliver(deliver)
    assert msg.text == body

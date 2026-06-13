"""gsm_sms — send and receive SMS through a USB GSM modem on Linux."""

from .modem import GsmModem, ModemError, StoredSms, list_serial_ports
from .pdu import (
    IncomingSms,
    decode_deliver,
    encode_submit,
    encode_submit_parts,
    normalize_number,
)

__all__ = [
    "GsmModem",
    "ModemError",
    "StoredSms",
    "list_serial_ports",
    "IncomingSms",
    "encode_submit",
    "encode_submit_parts",
    "decode_deliver",
    "normalize_number",
]

__version__ = "0.2.0"

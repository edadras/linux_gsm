"""gsm_sms — send and receive SMS through a USB GSM modem on Linux."""

from .modem import GsmModem, ModemError, StoredSms, list_serial_ports
from .pdu import (
    IncomingSms,
    StatusReport,
    decode_deliver,
    decode_status_report,
    decode_ussd,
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
    "StatusReport",
    "encode_submit",
    "encode_submit_parts",
    "decode_deliver",
    "decode_status_report",
    "decode_ussd",
    "normalize_number",
]

__version__ = "0.3.0"

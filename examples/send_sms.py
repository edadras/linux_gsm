"""Send a single SMS (works for long messages and any language).

Run: python examples/send_sms.py
"""

from gsm_sms import GsmModem

PORT = None  # None = autodetect, or e.g. "/dev/ttyUSB0"
PIN = None   # SIM PIN if the SIM is locked, e.g. "1234"
NUMBER = "+989120000000"
TEXT = "سلام! این یک پیام آزمایشی از پایتون است. Hello 🌍"

with GsmModem(PORT, pin=PIN) as modem:
    print("Waiting for network registration...")
    modem.wait_for_network()
    print(f"Signal quality (CSQ): {modem.signal_quality()}")
    modem.send_sms(NUMBER, TEXT)  # automatically split into parts if needed
    print(f"Message sent to {NUMBER}.")

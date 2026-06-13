"""Send a single SMS. Run: python examples/send_sms.py"""

from gsm_sms import GsmModem

PORT = None  # None = autodetect, or e.g. "/dev/ttyUSB0"
NUMBER = "+989120000000"
TEXT = "سلام! این یک پیام آزمایشی از پایتون است. Hello 🌍"

with GsmModem(PORT) as modem:
    print("Waiting for network registration...")
    modem.wait_for_network()
    print(f"Signal quality (CSQ): {modem.signal_quality()}")
    modem.send_sms(NUMBER, TEXT)
    print(f"Message sent to {NUMBER}.")

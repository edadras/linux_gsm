"""Read stored SMS, then listen for new ones in real time.

Run: python examples/receive_sms.py
"""

from gsm_sms import GsmModem

PORT = None  # None = autodetect, or e.g. "/dev/ttyUSB0"
PIN = None   # SIM PIN if the SIM is locked, e.g. "1234"

with GsmModem(PORT, pin=PIN) as modem:
    print("=== Messages already in storage ===")
    for sms in modem.read_all_sms():
        print(f"{sms.all_indices} {sms.status} {sms.timestamp}")
        print(f"  from: {sms.sender}")
        print(f"  text: {sms.text}")

    print("\n=== Waiting for new messages (Ctrl-C to stop) ===")

    def on_message(sms):
        print(f"NEW from {sms.sender} at {sms.timestamp}: {sms.text}")

    try:
        # listen() uses +CMTI notifications and reassembles multipart SMS.
        # Handled messages are deleted by default; pass delete_after=False to keep.
        modem.listen(on_message)
    except KeyboardInterrupt:
        print("\nStopped.")

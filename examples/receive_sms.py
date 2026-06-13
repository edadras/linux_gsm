"""Read all stored SMS, then listen for new ones.

Run: python examples/receive_sms.py
"""

from gsm_sms import GsmModem

PORT = None  # None = autodetect, or e.g. "/dev/ttyUSB0"

with GsmModem(PORT) as modem:
    print("=== Messages already in storage ===")
    for sms in modem.read_all_sms():
        print(f"[{sms.index}] {sms.status} {sms.timestamp}")
        print(f"  from: {sms.sender}")
        print(f"  text: {sms.text}")

    print("\n=== Waiting for new messages (Ctrl-C to stop) ===")
    try:
        while True:
            for sms in modem.wait_for_sms(poll_interval=5):
                print(f"NEW from {sms.sender} at {sms.timestamp}: {sms.text}")
                # Optionally remove it after handling:
                # modem.delete_sms(sms.index)
    except KeyboardInterrupt:
        print("\nStopped.")

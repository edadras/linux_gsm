"""Query balance / run a USSD code, and send an SMS with a delivery report.

Run: python examples/ussd_balance.py
"""

from gsm_sms import GsmModem

PORT = None        # None = autodetect, or e.g. "/dev/ttyUSB0"
PIN = None         # SIM PIN if the SIM is locked
BALANCE_CODE = "*555#"   # replace with your operator's balance code

with GsmModem(PORT, pin=PIN) as modem:
    modem.wait_for_network()

    # 1) USSD: ask the operator for the account balance.
    print("Balance:", modem.send_ussd(BALANCE_CODE))

    # 2) Send an SMS and ask for a delivery report.
    refs = modem.send_sms("+989120000000", "تست با گزارش تحویل", request_status=True)
    print("Sent, message reference(s):", refs)

    # 3) Later, check delivery reports that arrived in storage.
    for r in modem.read_status_reports():
        status = "delivered" if r.delivered else f"not delivered ({r.status_text})"
        print(f"ref {r.reference} -> {r.recipient}: {status} at {r.discharge_time}")

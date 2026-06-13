"""Command-line interface: python -m gsm_sms ...

Examples:
    python -m gsm_sms ports
    python -m gsm_sms info  --port /dev/ttyUSB0
    python -m gsm_sms send  --port /dev/ttyUSB0 --to +989120000000 --text "سلام"
    python -m gsm_sms list  --port /dev/ttyUSB0
    python -m gsm_sms listen --port /dev/ttyUSB0
"""

from __future__ import annotations

import argparse
import logging
import sys

from .modem import GsmModem, ModemError, list_serial_ports


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--port", default=None, help="serial device (default: autodetect)")
    p.add_argument("--baud", type=int, default=115200, help="baud rate")
    p.add_argument("--pin", default=None, help="SIM PIN, if the SIM is locked")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gsm_sms", description=__doc__)
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="log the AT command exchange")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("ports", help="list available serial ports")

    p_info = sub.add_parser("info", help="show modem/SIM/network status")
    _add_common(p_info)

    p_send = sub.add_parser("send", help="send an SMS (any length, any language)")
    _add_common(p_send)
    p_send.add_argument("--to", required=True, help="destination number, e.g. +98912...")
    p_send.add_argument("--text", required=True, help="message body")
    p_send.add_argument("--report", action="store_true",
                        help="request a delivery report")

    p_ussd = sub.add_parser("ussd", help="run a USSD code, e.g. *123# for balance")
    _add_common(p_ussd)
    p_ussd.add_argument("--code", required=True, help="USSD code, e.g. '*123#'")

    p_reports = sub.add_parser("reports", help="show stored delivery reports")
    _add_common(p_reports)

    p_list = sub.add_parser("list", help="list stored messages")
    _add_common(p_list)
    p_list.add_argument("--unread", action="store_true", help="only unread")

    p_listen = sub.add_parser("listen", help="wait for incoming messages")
    _add_common(p_listen)
    p_listen.add_argument("--keep", action="store_true",
                          help="do not delete messages after printing")

    args = parser.parse_args(argv)
    if args.verbose:
        logging.basicConfig(level=logging.DEBUG, format="%(message)s")

    if args.command == "ports":
        ports = list_serial_ports()
        print("\n".join(ports) if ports else "No serial ports found.")
        return 0

    try:
        with GsmModem(args.port, baudrate=args.baud, pin=args.pin) as modem:
            if args.command == "info":
                info = modem.modem_info()
                print(f"Port:               {modem.port}")
                print(f"Manufacturer:       {info['manufacturer']}")
                print(f"Model:              {info['model']}")
                print(f"Firmware:           {info['firmware']}")
                print(f"IMEI:               {info['imei']}")
                print(f"SIM status:         {modem.pin_status()}")
                print(f"SMSC:               {modem.get_smsc()}")
                print(f"Signal (CSQ 0-31):  {modem.signal_quality()}")
                print(f"Network registered: {modem.network_registered()}")
            elif args.command == "send":
                modem.wait_for_network()
                refs = modem.send_sms(args.to, args.text, request_status=args.report)
                suffix = f" (reference(s): {refs})" if refs else ""
                print(f"Sent to {args.to}.{suffix}")
            elif args.command == "ussd":
                modem.wait_for_network()
                print(modem.send_ussd(args.code))
            elif args.command == "reports":
                reports = modem.read_status_reports()
                if not reports:
                    print("No delivery reports in storage.")
                for r in reports:
                    mark = "✓" if r.delivered else "✗"
                    print(f"{mark} ref={r.reference} to {r.recipient}: "
                          f"{r.status_text} (at {r.discharge_time})")
            elif args.command == "list":
                for sms in modem.read_all_sms(only_unread=args.unread):
                    print(f"[{','.join(map(str, sms.all_indices))}] "
                          f"{sms.status} {sms.timestamp}")
                    print(f"  from: {sms.sender}")
                    print(f"  text: {sms.text}")
            elif args.command == "listen":
                print("Waiting for incoming SMS (Ctrl-C to stop)...")
                modem.listen(
                    lambda s: print(f"From {s.sender} at {s.timestamp}: {s.text}"),
                    delete_after=not args.keep,
                )
    except ModemError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Command-line interface: python -m gsm_sms ...

Examples:
    python -m gsm_sms ports
    python -m gsm_sms info --port /dev/ttyUSB0
    python -m gsm_sms send --port /dev/ttyUSB0 --to +989120000000 --text "سلام"
    python -m gsm_sms list --port /dev/ttyUSB0
    python -m gsm_sms listen --port /dev/ttyUSB0
"""

from __future__ import annotations

import argparse
import sys

from .modem import GsmModem, ModemError, list_serial_ports


def _add_port(p: argparse.ArgumentParser) -> None:
    p.add_argument("--port", default=None, help="serial device (default: autodetect)")
    p.add_argument("--baud", type=int, default=115200, help="baud rate")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gsm_sms", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("ports", help="list available serial ports")

    p_info = sub.add_parser("info", help="show signal/network status")
    _add_port(p_info)

    p_send = sub.add_parser("send", help="send an SMS")
    _add_port(p_send)
    p_send.add_argument("--to", required=True, help="destination number, e.g. +98912...")
    p_send.add_argument("--text", required=True, help="message body")

    p_list = sub.add_parser("list", help="list stored messages")
    _add_port(p_list)
    p_list.add_argument("--unread", action="store_true", help="only unread")

    p_listen = sub.add_parser("listen", help="wait for incoming messages")
    _add_port(p_listen)
    p_listen.add_argument("--interval", type=float, default=5.0)

    args = parser.parse_args(argv)

    if args.command == "ports":
        ports = list_serial_ports()
        if not ports:
            print("No serial ports found.")
        for port in ports:
            print(port)
        return 0

    try:
        with GsmModem(args.port, baudrate=args.baud) as modem:
            if args.command == "info":
                print(f"Port:               {modem.port}")
                print(f"Signal (CSQ 0-31):  {modem.signal_quality()}")
                print(f"Network registered: {modem.network_registered()}")
            elif args.command == "send":
                modem.wait_for_network()
                modem.send_sms(args.to, args.text)
                print(f"Sent to {args.to}.")
            elif args.command == "list":
                for sms in modem.read_all_sms(only_unread=args.unread):
                    print(f"[{sms.index}] {sms.status} {sms.timestamp}")
                    print(f"  from: {sms.sender}")
                    print(f"  text: {sms.text}")
            elif args.command == "listen":
                print("Waiting for incoming SMS (Ctrl-C to stop)...")
                while True:
                    for sms in modem.wait_for_sms(poll_interval=args.interval):
                        print(f"From {sms.sender} at {sms.timestamp}: {sms.text}")
    except ModemError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

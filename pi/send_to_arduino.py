"""
send_to_arduino.py

Streams a G-code file line-by-line over USB serial to the Arduino Uno
running arduino/plotter_firmware/plotter_firmware.ino.

Features:
  - Waits for the firmware READY banner after USB auto-reset
  - Sends one command at a time and waits for "ok" or "err:*"
  - Strips comments/blank lines and blocks lines longer than 95 bytes
  - Sends '!' + newline + M112 on Ctrl+C to lift the pen and kill motors
  - Supports --dry-run and --list-ports for testing without the frame wired up

Examples:
  python3 pi/send_to_arduino.py --list-ports
  python3 pi/send_to_arduino.py output/dogfight_sample.gcode --dry-run
  python3 pi/send_to_arduino.py output/dogfight_sample.gcode --port /dev/ttyACM0
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import TextIO

import config

# plotter_firmware.ino uses LINE_BUF_SIZE = 96 (95 chars + null terminator).
MAX_LINE_BYTES = 95
READY_TIMEOUT_SEC = 6.0
FALLBACK_PING_TIMEOUT_SEC = 2.0


def strip_gcode_line(raw: str) -> str:
    return raw.split(";", 1)[0].strip()


def load_commands(path: Path) -> list[tuple[int, str]]:
    if not path.is_file():
        raise FileNotFoundError(f"G-code file not found: {path}")

    commands: list[tuple[int, str]] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        cmd = strip_gcode_line(raw)
        if not cmd:
            continue
        try:
            encoded = cmd.encode("ascii")
        except UnicodeEncodeError as exc:
            raise ValueError(f"Line {line_no} contains non-ASCII text: {cmd!r}") from exc
        if len(encoded) > MAX_LINE_BYTES:
            raise ValueError(
                f"Line {line_no} is {len(encoded)} bytes (firmware limit is {MAX_LINE_BYTES}): {cmd}"
            )
        commands.append((line_no, cmd))

    if not commands:
        raise ValueError(f"No executable G-code commands found in {path}")
    return commands


def list_serial_ports() -> None:
    try:
        from serial.tools import list_ports
    except ImportError:
        print("pyserial is not installed. Run: pip install -r pi/requirements.txt")
        sys.exit(1)

    ports = sorted(list_ports.comports(), key=lambda p: p.device)
    if not ports:
        print("No serial ports detected.")
        return

    print("Detected serial ports:")
    for port in ports:
        ids = f" [{port.vid:04X}:{port.pid:04X}]" if port.vid is not None and port.pid is not None else ""
        print(f"  {port.device} - {port.description}{ids}")


def write_log(log_file: TextIO | None, msg: str) -> None:
    if log_file is None:
        return
    stamp = datetime.now().strftime("%H:%M:%S")
    log_file.write(f"[{stamp}] {msg}\n")
    log_file.flush()


def read_serial_line(ser) -> str:
    raw = ser.readline()
    if not raw:
        return ""
    return raw.decode("ascii", errors="replace").strip()


def wait_for_ready(ser, timeout_sec: float, log_file: TextIO | None) -> bool:
    """Wait for Arduino boot banner; fall back to M114 if auto-reset did not fire."""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        line = read_serial_line(ser)
        if not line:
            continue
        write_log(log_file, f"<- {line}")
        if line.upper() == "READY":
            return True

    # Some USB-serial boards or adapters skip DTR reset, so probe with M114.
    print("No READY banner seen; probing firmware with M114...")
    ser.reset_input_buffer()
    ser.write(b"M114\n")
    ser.flush()
    write_log(log_file, "-> M114 (probe)")

    ping_deadline = time.monotonic() + FALLBACK_PING_TIMEOUT_SEC
    while time.monotonic() < ping_deadline:
        line = read_serial_line(ser)
        if not line:
            continue
        write_log(log_file, f"<- {line}")
        if line.lower() == "ok":
            return True
    return False


def send_and_wait(ser, cmd: str, timeout_sec: float, log_file: TextIO | None) -> tuple[str, list[str]]:
    ser.write((cmd + "\n").encode("ascii"))
    ser.flush()
    write_log(log_file, f"-> {cmd}")

    info_lines: list[str] = []
    deadline = time.monotonic() + timeout_sec

    while time.monotonic() < deadline:
        resp = read_serial_line(ser)
        if not resp:
            continue
        write_log(log_file, f"<- {resp}")
        low = resp.lower()
        if low == "ok":
            return "ok", info_lines
        if low.startswith("err:"):
            return resp, info_lines
        info_lines.append(resp)

    return "err:timeout", info_lines


def safe_abort(ser, log_file: TextIO | None) -> None:
    """Stop motion immediately, lift the pen, and disable stepper drivers."""
    try:
        # '!' cuts an active move inside moveToSteps(); '\n' clears the line buffer
        # in case the Arduino happened to be idle when '!' arrived.
        ser.write(b"!")
        ser.flush()
        write_log(log_file, "-> ! (instant abort)")
        time.sleep(0.15)

        ser.write(b"\n")
        ser.flush()
        time.sleep(0.05)

        ser.write(b"M112\n")
        ser.flush()
        write_log(log_file, "-> M112 (emergency stop)")

        drain_until = time.monotonic() + 0.6
        while time.monotonic() < drain_until:
            line = read_serial_line(ser)
            if line:
                print(f"   arduino: {line}")
                write_log(log_file, f"<- {line}")
    except Exception as exc:
        print(f"Warning: could not complete abort sequence ({exc}). Cut 12 V power if needed.")
        write_log(log_file, f"abort_error: {exc}")


def run_dry(commands: list[tuple[int, str]], gcode_path: Path) -> None:
    print(f"Dry run for {gcode_path} ({len(commands)} commands, nothing sent):")
    for idx, (line_no, cmd) in enumerate(commands, start=1):
        print(f"  [{idx:4d}/{len(commands)}] L{line_no:<4d} {cmd}")
    print("Dry run finished cleanly (all lines are ASCII and <= 95 bytes).")


def stream_file(
    commands: list[tuple[int, str]],
    port: str,
    baud: int,
    cmd_timeout: float,
    log_path: Path | None,
) -> int:
    try:
        import serial
    except ImportError:
        print("pyserial is not installed. Run: pip install -r pi/requirements.txt")
        return 1

    log_file: TextIO | None = None
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_file = log_path.open("w", encoding="utf-8")

    started = time.monotonic()
    try:
        print(f"Opening {port} at {baud} baud...")
        # Short read timeout keeps Ctrl+C responsive during long moves.
        with serial.Serial(port=port, baudrate=baud, timeout=0.5, write_timeout=2.0) as ser:
            print("Waiting for Arduino READY...")
            if not wait_for_ready(ser, READY_TIMEOUT_SEC, log_file):
                print("Error: Arduino did not respond with READY or M114 ok.")
                print("Check the port (--list-ports), baud rate, and flashed firmware.")
                return 1

            print(f"Connected. Streaming {len(commands)} command(s)...")
            write_log(log_file, f"connected port={port} baud={baud} commands={len(commands)}")

            try:
                for idx, (line_no, cmd) in enumerate(commands, start=1):
                    status, info_lines = send_and_wait(ser, cmd, cmd_timeout, log_file)
                    for info in info_lines:
                        print(f"   arduino: {info}")
                    print(f"[{idx:4d}/{len(commands)}] {cmd} -> {status}")

                    if status != "ok":
                        print(f"Stopped at line {line_no} ({cmd}) because Arduino returned: {status}")
                        safe_abort(ser, log_file)
                        return 1
            except KeyboardInterrupt:
                print("\nInterrupted by user. Sending abort + M112...")
                safe_abort(ser, log_file)
                return 130

            elapsed = time.monotonic() - started
            print(f"Done in {elapsed:.1f} s.")
            write_log(log_file, f"completed elapsed={elapsed:.1f}s")
            return 0
    except Exception as exc:
        print(f"Serial error: {exc}")
        write_log(log_file, f"serial_error: {exc}")
        return 1
    finally:
        if log_file is not None:
            log_file.close()
            print(f"Log saved: {log_path}")


def main() -> None:
    # A full 150x150 mm diagonal at 900 mm/min takes ~14 s, so give moves
    # plenty of headroom above config.SERIAL_TIMEOUT_SEC (10 s).
    default_cmd_timeout = max(config.SERIAL_TIMEOUT_SEC, 30.0)

    parser = argparse.ArgumentParser(description="Stream G-code over USB serial to the plotter Arduino.")
    parser.add_argument("gcode", nargs="?", type=Path, help="Path to the .gcode file to plot.")
    parser.add_argument("--port", default=config.SERIAL_PORT, help=f"Serial port (default: {config.SERIAL_PORT}).")
    parser.add_argument("--baud", type=int, default=config.SERIAL_BAUD, help=f"Baud rate (default: {config.SERIAL_BAUD}).")
    parser.add_argument(
        "--timeout",
        type=float,
        default=default_cmd_timeout,
        help=f"Max seconds to wait for each ok reply (default: {default_cmd_timeout:.0f}).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print validated commands without opening serial.")
    parser.add_argument("--list-ports", action="store_true", help="List available USB serial ports and exit.")
    parser.add_argument("-y", "--yes", action="store_true", help="Skip the pre-flight confirmation prompt.")
    parser.add_argument("--log", type=Path, help="Custom path for session log file.")
    parser.add_argument("--no-log", action="store_true", help="Do not write a session log file.")
    args = parser.parse_args()

    if args.list_ports:
        list_serial_ports()
        return

    if not args.gcode:
        parser.error("Provide a .gcode file path, or use --list-ports.")

    try:
        commands = load_commands(args.gcode)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}")
        sys.exit(1)

    if args.dry_run:
        run_dry(commands, args.gcode)
        return

    if not args.yes:
        print(f"Ready to stream {len(commands)} commands from {args.gcode} to {args.port} ({args.baud} baud).")
        try:
            input("Park the pen at bottom-left (0, 0) and clear the frame. Press Enter to start (Ctrl+C to cancel): ")
        except KeyboardInterrupt:
            print("\nCancelled.")
            sys.exit(130)

    if args.no_log:
        log_path = None
    elif args.log:
        log_path = args.log
    else:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = config.OUTPUT_DIR / f"plot_{stamp}.log"

    code = stream_file(commands, args.port, args.baud, args.timeout, log_path)
    sys.exit(code)


if __name__ == "__main__":
    main()

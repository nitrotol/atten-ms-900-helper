"""Atten MS-900 soldering station over its USB port (FT232R, /dev/atten).

Protocol: https://github.com/nitrotol/atten-ms-900-protocol

Standard library only. Shared by the `atten` command-line utility and the GUI
(https://github.com/nitrotol/atten-ms-900-gui).

    from atten_ms900 import Station
    with Station() as st:
        print(st.status())
        st.set_temp(1, 320)

Every exchange with the station holds an advisory flock() on the port, so several
programs using this module (the GUI and `atten` in a terminal) can share it.
"""
import fcntl
import os
import select
import struct
import termios
import time

__version__ = "0.2.0"

DEFAULT_DEV = "/dev/atten"
SOF = 0xF2
ACK = 0x06
NAK = 0x15

TOOLS = {0: "GT-Y050", 1: "GT-Y130", 2: "GT-Y150", 3: "GT-N100", 4: "GT-X150",
         5: "GT-D100", 6: "AP-552B", 8: None, 15: None}  # 8 and 15: no tool
STATES = {0: "normal", 1: "sleep", 2: "H-E", 3: "S-E", 4: "starting"}
ERRORS = {"00": "unknown command", "01": "bad parameter", "02": "wrong parameter length",
          "03": "command cannot be executed", "04": "value out of range"}
TEMP_RANGE = {"C": (150, 500), "F": (302, 932)}
AIR_RANGE = (25, 99)
SLEEP_RANGE = (0, 120)
CAL_RANGE = {"C": (-50, 50), "F": (-90, 90)}
CHANNELS = (1, 2, 3)  # channel 3 is the hot-air gun


class StationError(RuntimeError):
    """The station did not answer, answered garbage, or refused the command."""


class Refused(StationError):
    """The station answered with an N frame; .code is its two-digit error code."""

    def __init__(self, cmd, code):
        self.cmd, self.code = cmd, code
        super().__init__(f"{cmd}: refused by the station: {ERRORS.get(code, 'error ' + code)}")


class PortError(StationError):
    """The port cannot be opened or has gone away (unplugged, grabbed by a VM, ...)."""


# --- framing ---------------------------------------------------------------------------

def crc16(data: bytes) -> int:
    """CRC-16/MODBUS."""
    c = 0xFFFF
    for x in data:
        c ^= x
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return c


def frame(cmd: str) -> bytes:
    body = b"\xaa" + cmd.encode("ascii")
    f = bytes([SOF]) + struct.pack(">H", len(body)) + body
    return f + struct.pack("<H", crc16(f))


def parse_frame(buf: bytes):
    """Return the payload (from AA up to the CRC) of the first complete frame in buf, or None."""
    i = buf.find(bytes([SOF]))
    if i < 0 or len(buf) < i + 3:
        return None
    n = struct.unpack(">H", buf[i + 1:i + 3])[0]
    if len(buf) < i + 5 + n:
        return None
    f = buf[i:i + 3 + n]
    (crc,) = struct.unpack("<H", buf[i + 3 + n:i + 5 + n])
    if crc != crc16(f):
        raise StationError(f"CRC mismatch: {buf.hex(' ')}")
    return f[3:]


# --- command strings -------------------------------------------------------------------

def _ch(ch, allow_all=True) -> str:
    if ch in CHANNELS:
        return str(ch)
    if allow_all and ch in (0, "all"):
        return "0"
    raise ValueError(f"channel must be 1, 2, 3{' or all' if allow_all else ''}, not {ch!r}")


def _num(v, lo, hi, what) -> str:
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise ValueError(f"{what} must be a whole number from {lo} to {hi}, not {v!r}")
    return f"{v:03d}"


def cal_digits(offset: int) -> str:
    """Three-character parameter of C6x for a calibration offset.

    The manual gives the range -50..50 °C but not the encoding of a negative value;
    "-05" (sign in place of the leading zero) is a guess that still needs checking on
    the station.
    """
    return f"{offset:03d}" if offset >= 0 else f"-{-offset:02d}"


def is_heating_command(cmd: str) -> bool:
    """True for raw commands that start heating or reset the station (C2x but C24, C00)."""
    return cmd.startswith("C2") and cmd != "C24" or cmd == "C00"


# --- state -----------------------------------------------------------------------------

def decode_flags(b0: int, b1: int) -> dict:
    return {
        "unit": "F" if b0 & 0x01 else "C",
        "beep": not b0 & 0x80,
        "on": {c: bool(b0 & (1 << c)) for c in CHANNELS},
        "locked": {c: bool(b0 & (1 << (c + 3))) for c in CHANNELS},
        "tool": {1: b1 & 0x0F, 2: b1 >> 4},
    }


def decode_status(d: bytes) -> dict:
    """Decode the 19 data bytes of a C10 reply."""
    if len(d) != 19:
        raise StationError(f"C10: unexpected reply length {len(d)}: {d.hex(' ')}")
    f = decode_flags(d[0], d[1])
    w = struct.unpack(">6H", d[7:19])  # set 3, 2, 1, then actual 3, 2, 1
    st = {1: d[5], 2: d[4], 3: d[3]}
    channels = {}
    for c in CHANNELS:
        tool = "hot air" if c == 3 else TOOLS.get(f["tool"][c], f"unknown ({f['tool'][c]:X})")
        channels[c] = {
            "tool": tool,
            "on": f["on"][c],
            "locked": f["locked"][c],
            "state": STATES.get(st[c], f"unknown ({st[c]})"),
            "set": w[2 - (c - 1)],
            "actual": w[5 - (c - 1)],
        }
    starting = d[1] == 0 and w[3] == w[4] == w[5]  # placeholders sent right after power-on
    if starting:
        for c in (1, 2):
            channels[c]["tool"] = "?"
    return {"unit": f["unit"], "beep": f["beep"], "air": d[6], "pen": bool(d[2] & 1),
            "starting": starting, "channels": channels}


# --- the station -----------------------------------------------------------------------

class Station:
    """One station on a serial port. Opens the port lazily; close() releases it."""

    def __init__(self, dev=None, timeout=1.0, lock_timeout=5.0):
        self.dev = dev or os.environ.get("ATTEN_DEV") or DEFAULT_DEV
        self.timeout = timeout
        self.lock_timeout = lock_timeout
        self.fd = None
        self.trace = None  # optional callable(direction, bytes): "tx" / "rx"

    # port

    def open(self):
        if self.fd is not None:
            return
        try:
            fd = os.open(self.dev, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as e:
            raise PortError(f"{self.dev}: {e.strerror} (is the station connected? is the udev "
                            "rule installed? has a VM grabbed the port?)") from None
        try:
            a = termios.tcgetattr(fd)
            a[0] = a[1] = a[3] = 0
            a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
            a[4] = a[5] = termios.B115200
            a[6][termios.VMIN], a[6][termios.VTIME] = 0, 0
            termios.tcsetattr(fd, termios.TCSANOW, a)
            termios.tcflush(fd, termios.TCIOFLUSH)
        except (OSError, termios.error) as e:
            os.close(fd)
            raise PortError(f"{self.dev}: {e}") from None
        self.fd = fd

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()

    def _lock(self):
        end = time.monotonic() + self.lock_timeout
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                if time.monotonic() > end:
                    raise StationError(f"{self.dev} is busy: another program holds it") from None
                time.sleep(0.02)

    # exchange

    def xfer(self, cmd: str, timeout=None) -> bytes:
        """Send cmd and return the raw reply payload (AA ...). A bare NAK raises StationError.

        An I/O error (port unplugged) closes the port and raises PortError; the next call
        opens it again.
        """
        self.open()
        try:
            self._lock()
            try:
                return self._xfer(cmd, timeout or self.timeout)
            finally:
                if self.fd is not None:
                    fcntl.flock(self.fd, fcntl.LOCK_UN)
        except OSError as e:
            self.close()
            raise PortError(f"{self.dev}: {e.strerror or e}") from None

    def _xfer(self, cmd, timeout):
        fd = self.fd
        termios.tcflush(fd, termios.TCIFLUSH)
        out = frame(cmd)
        if self.trace:
            self.trace("tx", out)
        os.write(fd, out)
        buf = b""
        end = time.monotonic() + timeout
        try:
            while time.monotonic() < end:
                r, _, _ = select.select([fd], [], [], 0.05)
                if r:
                    chunk = os.read(fd, 4096)
                    if not chunk:  # readable but empty: the device went away
                        raise OSError(5, "device disconnected")
                    buf += chunk
                    p = parse_frame(buf)
                    if p is not None:
                        return p
                    if buf.lstrip(bytes([ACK])) == bytes([NAK]):
                        end = min(end, time.monotonic() + 0.2)  # a frame would follow at once
        finally:
            if self.trace and buf:
                self.trace("rx", buf)
        if buf.lstrip(bytes([ACK])) == bytes([NAK]):
            raise StationError(f"{cmd}: rejected (NAK)")
        raise StationError(f"no reply to {cmd} (received: {buf.hex(' ') or 'nothing'}; "
                           "is the station switched on?)")

    def command(self, cmd: str) -> bytes:
        """Send cmd and return the data of a positive reply; an N reply raises Refused."""
        p = self.xfer(cmd)
        code = cmd[1:3].encode()
        if len(p) < 4 or p[0] != 0xAA or p[2:4] != code:
            raise StationError(f"{cmd}: unexpected reply {p.hex(' ')}")
        if p[1:2] == b"N":
            raise Refused(cmd, p[4:6].decode("ascii", "replace"))
        if p[1:2] != b"P":
            raise StationError(f"{cmd}: unexpected reply {p.hex(' ')}")
        return p[4:]

    # reading

    def status(self) -> dict:
        return decode_status(self.command("C10"))

    # control; each returns the reply data (flag bytes first, see the protocol)

    def on(self, ch) -> bytes:
        """Turn a channel (1, 2, 3 or 0/"all") on: this starts heating."""
        return self.command("C2" + _ch(ch))

    def off(self, ch) -> bytes:
        return self.command("C3" + _ch(ch))

    def set_temp(self, ch, value: int, unit="C") -> bytes:
        """Set temperature in the station's current unit (pass it as unit)."""
        return self.command("C5" + _ch(ch, False)
                            + _num(value, *TEMP_RANGE[unit], f"temperature in °{unit}"))

    def set_air(self, value: int) -> bytes:
        return self.command("C54" + _num(value, *AIR_RANGE, "air flow"))

    def pen(self, on: bool) -> bytes:
        return self.command("C24" if on else "C34")

    def set_sleep(self, ch, minutes: int) -> bytes:
        if ch not in (1, 2):
            raise ValueError("the sleep timer exists for channels 1 and 2 only")
        return self.command(f"C7{ch}" + _num(minutes, *SLEEP_RANGE, "sleep time in minutes"))

    def lock(self, ch, locked: bool) -> bytes:
        return self.command("C8" + _ch(ch) + ("1" if locked else "0"))

    def beep(self, on: bool) -> bytes:
        return self.command("C42" + ("0" if on else "1"))

    def set_unit(self, unit: str) -> bytes:
        if unit not in ("C", "F"):
            raise ValueError(f"unit must be C or F, not {unit!r}")
        return self.command("C41" + ("1" if unit == "F" else "0"))

    def calibrate(self, ch, offset: int, unit="C") -> bytes:
        """Temperature calibration offset of a channel. Negative values: see cal_digits()."""
        lo, hi = CAL_RANGE[unit]
        if not isinstance(offset, int) or not lo <= offset <= hi:
            raise ValueError(f"calibration offset must be {lo}..{hi} °{unit}, not {offset!r}")
        return self.command("C6" + _ch(ch, False) + cal_digits(offset))

    def factory_reset(self) -> bytes:
        return self.command("C00")

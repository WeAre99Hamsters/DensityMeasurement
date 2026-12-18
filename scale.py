"""Serial port selection and live MT-SICS communication for Density Measurement."""
from dataclasses import dataclass
import json
import re
import math
import serial
from serial.tools import list_ports
from balance_test import PORT, RESPONSE_TIMEOUT, READ_SLICE, read_response


def ports():
    return {p.device.upper():p for p in sorted(list_ports.comports())
            if re.fullmatch(r"COM[1-9]\d*", p.device, re.I)}


def port_name(text):
    text = text.strip().upper()
    if text.isdecimal():
        text = "COM" + text
    if not re.fullmatch(r"COM[1-9]\d{0,3}", text):
        raise ValueError("Enter a port such as COM8 or 8.")
    return text


def adapter(info):
    if info and info.serial_number:
        return f"{info.vid}:{info.pid}:{info.serial_number}"
    return ""


def preferred(path, available):
    """Use the remembered adapter first. Do not probe unrelated serial devices."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        last = port_name(saved["port"])
        identity = saved.get("adapter")
    except (ValueError, OSError, TypeError, KeyError, AttributeError):
        last, identity = PORT, ""
    if identity:
        matches = [name for name,p in available.items() if adapter(p)==identity]
        if len(matches)==1:
            return matches[0]
        if last in matches:
            return last
    elif last in available:
        return last
    branded = [name for name,p in available.items()
               if "mettler" in f"{p.manufacturer} {p.description}".lower()]
    if len(branded)==1:
        return branded[0]
    # A replacement adapter on the same port needs explicit selection.
    return "" if identity and last in available else last


def connect(name):
    return serial.Serial(port_name(name), 9600, bytesize=8, parity="N", stopbits=1,
                         xonxoff=True, rtscts=False, dsrdtr=False,
                         timeout=READ_SLICE, write_timeout=2)


def exchange(link, command, timeout):
    data = command.encode("ascii")+b"\r\n"
    if link.write(data)!=len(data):
        raise ValueError("Incomplete request to the balance.")
    reply = read_response(link, timeout)
    if not reply.endswith(b"\r\n"):
        raise ValueError(f"No complete reply within {timeout} s. Check the port and cable.")
    return reply


@dataclass(frozen=True)
class Weight:
    grams: float
    stable: bool
    raw: str


class BalanceStatus(ValueError):
    """The scale replied but cannot currently supply a weight."""


def weight(link, live=False):
    reply = exchange(link, "SI" if live else "S", 2.5 if live else RESPONSE_TIMEOUT)
    errors = {b"S I": "Balance busy or unstable. Let it settle.",
              b"S +": "Overload. Check the load.", b"S -": "Underload. Check the pan.",
              b"ES": "Command not recognized. Check the selected port.",
              b"ET": "Transmission error. Check the cable."}
    key = b" ".join(reply.split()[:2])
    if key in (b"S I", b"S +", b"S -"):
        raise BalanceStatus(errors[key])
    if key in errors:
        raise ValueError(errors[key])
    match = re.fullmatch(rb"S +([SD]) +([+-]?(?:\d+(?:\.\d*)?|\.\d+)) +g *\r\n",reply)
    if not match or not math.isfinite(float(match[2])):
        raise ValueError(f"Expected a weight in grams. Received {reply[:48]!r}")
    stable = match[1]==b"S"
    if not live and not stable:
        raise ValueError("Weight is unstable. Let it settle.")
    return Weight(float(match[2]),stable,reply.decode("ascii"))


def adjust(link, command):
    """Never retry a command that changes the scale, even on a timeout."""
    if command not in ("Z","T"):
        raise ValueError("Unknown balance command.")
    reply = exchange(link,command,RESPONSE_TIMEOUT)
    fields = reply.split()
    if command=="Z" and fields==[b"Z",b"A"]:
        return "Zero confirmed. The previous tare was cleared."
    if command=="T":
        m = re.fullmatch(rb"T +S +([+-]?(?:\d+(?:\.\d*)?|\.\d+)) +g *\r\n",reply)
        if m:
            return f"Tare confirmed at {m[1].decode()} g."
    if len(fields)==2 and fields[0]==command.encode():
        if fields[1]==b"I":
            raise ValueError("Balance busy or not stable. Check the pan.")
        if fields[1] in (b"+",b"-"):
            raise ValueError("Load outside the allowed range.")
    raise ValueError(f"Unrecognized reply {reply[:48]!r}. Check the display.")

"""Request one stable weight from a METTLER TOLEDO WXS205SDU/15."""

from time import monotonic

import serial

PORT = "COM8"
RESPONSE_TIMEOUT = 30
READ_SLICE = 0.1  # Keep the Windows serial configuration fixed between bytes.
COMMAND = b"S\r\n"


def read_response(port, timeout=RESPONSE_TIMEOUT):
    """Apply one deadline to the entire CRLF-terminated response."""
    deadline = monotonic() + timeout
    data = bytearray()
    # Setting port.timeout reconfigures the driver on Windows. Instead use
    # short, fixed reads and a separate deadline for the entire MT-SICS line.
    while len(data) < 256 and monotonic() < deadline:
        chunk = port.read(1)
        if chunk:
            data.extend(chunk)
            if data.endswith(b"\r\n"):
                break
    return bytes(data)


def main():
    try:
        with serial.Serial(
            port=PORT,
            baudrate=9600,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            xonxoff=True,
            rtscts=False,
            dsrdtr=False,
            timeout=READ_SLICE,
            write_timeout=5,
        ) as port:
            if port.write(COMMAND) != len(COMMAND):
                print("Could not send the complete weight request.")
                return 1
            raw = read_response(port)
    except (serial.SerialException, OSError) as exc:
        print(f"Communication error on {PORT}: {exc}")
        return 1

    print(f"Raw response: {raw!r}")
    if not raw:
        print(f"No response from {PORT} within {RESPONSE_TIMEOUT} seconds.")
        return 1
    if not raw.endswith(b"\r\n"):
        print("Incomplete response. Timed out waiting for CRLF.")
        return 1

    fields = raw.decode("ascii", errors="replace").split()
    if fields[:2] == ["S", "S"] and len(fields) >= 4:
        print("Stable weight:", " ".join(fields[2:]))
        return 0

    messages = {
        "S I": "No stable reading. The balance may be busy or unable to stabilize.",
        "S D": "Weight is unstable. Wait for it to settle and try again.",
        "S +": "Balance overload.",
        "S -": "Balance underload.",
        "ES": "The balance reported a syntax error.",
        "ET": "The balance reported a transmission error.",
        "EL": "The balance reported a logical error.",
    }
    print(messages.get(" ".join(fields[:2]), "Unexpected balance response."))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())


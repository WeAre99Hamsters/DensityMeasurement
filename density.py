"""Acquisition and calculations for a liquid density run."""
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from statistics import mean, stdev
import json
import math
import os
import sys
import tempfile
import scale
from balance_test import PORT

# Installed apps may live in Program Files or unpack to a temporary folder.
if getattr(sys, "frozen", False):
    RUNS = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "DensityMeasurement" / "Runs"
else:
    RUNS = Path(__file__).resolve().parent / "Runs"
PHASES = ("Before aspiration", "After aspiration", "After dispense")


def weigh(port=PORT):
    with scale.connect(port) as link:
        reading = scale.weight(link)
    return reading.grams, reading.raw


def now():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def atomic(path, write):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
    try:
        write(name)
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)


@dataclass
class Run:
    name: str
    volume: float
    started: str = field(default_factory=now)
    events: list = field(default_factory=list)
    temperature_c: float | None = None
    humidity_rh: float | None = None

    def __post_init__(self):
        self.name = self.name.strip()
        if not self.name or len(self.name) > 100 or not self.name.isprintable():
            raise ValueError("Enter a reagent name (1–100 printable characters).")
        if self.temperature_c is not None and not math.isfinite(self.temperature_c):
            raise ValueError("Enter a numeric room temperature in °C.")
        if self.humidity_rh is not None and not 0 <= self.humidity_rh <= 100:
            raise ValueError("Relative humidity must be between 0 and 100 % RH.")
        if not math.isfinite(self.volume) or self.volume <= 0:
            raise ValueError("Enter a positive volume in µL.")

    @property
    def active(self):
        return [event for event in self.events if "undone" not in event]

    @property
    def phase(self):
        return len(self.active) % 3

    def record(self, grams, raw="", port=PORT):
        if not math.isfinite(grams) or grams <= 0:
            raise ValueError("Expected the gross weight of the tube with liquid. Check the pan and tare.")
        readings = self.active
        trial, phase = divmod(len(readings), 3)
        if phase == 1 and grams >= readings[-1]["g"]:
            raise ValueError("Expected less mass after aspiration. Check the tube before retrying.")
        if phase == 2 and grams <= readings[-1]["g"]:
            raise ValueError("Expected more mass after dispensing. Check the tube before retrying.")
        self.events.append(dict(time=now(), trial=trial+1, phase=PHASES[phase], g=grams, raw=raw, port=port))

    def undo(self):
        if self.active:
            self.active[-1]["undone"] = now()

    def rows(self):
        """mg/µL equals g/mL. Both estimates assume the entered pipette volume."""
        readings = self.active
        for i in range(0, len(readings), 3):
            a, b, c = ([e["g"] for e in readings[i:i+3]] + [None, None])[:3]
            removed = returned = loss = out_density = back_density = None
            loss_fraction = None
            status = "Incomplete"
            if b is not None:
                removed = round((a-b)*1000, 9)
                out_density = removed / self.volume
            if c is not None:
                returned = round((c-b)*1000, 9)
                back_density = returned / self.volume
                loss = round((a-c)*1000, 9)
                # Signed net loss, relative to the amount aspirated.
                # Keep this as a fraction for both Excel and Python % formatting.
                if removed:
                    loss_fraction = loss / removed
                status = "Mass gain" if c > a else "Complete"
            yield [i//3+1, a, b, c, removed, returned, loss, out_density, back_density,
                   loss_fraction, status]

    def stats(self):
        """Summarize aspirated, dispensed and paired mean densities in that order."""
        complete = [(r[7], r[8]) for r in self.rows() if r[3] is not None]
        # Each trial contributes one value to each series, including the
        # combined SD and CV. Never average rounded display values.
        for values in ([out for out, back in complete],
                       [back for out, back in complete],
                       [(out + back) / 2 for out, back in complete]):
            avg = mean(values) if values else None
            sd = stdev(values) if len(values) > 1 else None
            yield [len(values), avg, sd, sd/avg if sd is not None and avg else None]

    def save(self, directory):
        data = json.dumps(asdict(self), ensure_ascii=False, allow_nan=False)
        atomic(directory / "session.json", lambda p: p.write_text(data, encoding="utf-8"))

    @classmethod
    def load(cls, directory):
        data = json.loads((directory / "session.json").read_text(encoding="utf-8"))
        if "name" not in data or "volume" not in data:
            raise ValueError("This is not a single-reagent run. Open its original Excel report instead.")
        return cls(**data)

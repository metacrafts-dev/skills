"""The project board engine. VERSION is what the timer unit, engine.json and sync.json carry."""
import re

VERSION = "0.1.2"


def vtuple(value):
    """A version as numbers that can be compared: "0.10.1" -> (0, 10, 1); no numbers -> ()."""
    return tuple(int(part) for part in re.findall(r"\d+", str(value or "")))

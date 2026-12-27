"""The stand-in for systemctl, tailscale, curl and gh when PROJECT_BOARD_DRY=1 (guides/design.md, section 3)."""
import json
import os

from . import safe

KEYS = ("stdout", "out", "output", "result")


def _log_text(text):
    """Text for dry.log with secret lines hidden: the arguments themselves are never logged."""
    if not text:
        return ""
    lines = []
    for line in str(text).splitlines():
        low = line.strip().lower()
        if low.startswith("url =") or "chat_id=" in low or low.startswith('data-urlencode = "parse_mode'):
            continue
        lines.append("[hidden: looks like a secret]" if safe.looks_secret(line) else line)
    return "\n".join(lines)


def answer(home, program, arguments, input=None):
    """Write the call to dry.log; answer (text, exit code, stderr) from dry/<program>.json when there is one.

    dry.log keeps the program, the number of arguments and the text on stdin after cleaning; an argument
    may hold a secret or a token and is never written. The answer file may be a text, or an object with
    "stdout" (or out, output, result), and with "code" and "stderr" when the call is meant to fail.
    """
    line = " ".join([program, str(len(arguments))])
    cleaned = _log_text(input)
    if cleaned:
        line += " " + cleaned
    with open(os.path.join(home, "dry.log"), "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    try:
        with open(os.path.join(home, "dry", program + ".json"), "r", encoding="utf-8") as handle:
            raw = handle.read()
    except OSError:
        return "", 0, ""
    try:
        value = json.loads(raw)
    except ValueError:
        return raw, 0, ""
    if not isinstance(value, dict):
        return (value if isinstance(value, str) else raw), 0, ""
    text = next((value[key] for key in KEYS if isinstance(value.get(key), str)), None)
    code = value.get("code")
    code = code if isinstance(code, int) and not isinstance(code, bool) else 0
    stderr = value.get("stderr")
    if text is None:
        text = "" if code else raw
    return text, code, (stderr if isinstance(stderr, str) else "")

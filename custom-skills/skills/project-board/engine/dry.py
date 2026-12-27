"""The stand-in for systemctl, tailscale, curl and gh when PROJECT_BOARD_DRY=1 (guides/design.md, section 3)."""
import json
import os

KEYS = ("stdout", "out", "output", "result")


def answer(home, program, arguments):
    """Write the call to dry.log; answer (text, exit code, stderr) from dry/<program>.json when there is one.

    The answer file may be a text, or an object with "stdout" (or out, output, result), and with
    "code" and "stderr" when the call is meant to fail. A call that fails says nothing on stdout
    unless the answer file gives one: never the answer file itself, which a real program does not print.
    """
    with open(os.path.join(home, "dry.log"), "a", encoding="utf-8") as handle:
        handle.write(" ".join([program] + [str(arg) for arg in arguments]) + "\n")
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

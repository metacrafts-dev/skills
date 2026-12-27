"""Mermaid is fetched once, checked, cached in the state folder and copied into the site."""
import hashlib
import os
import time
from urllib import request as urlrequest

from . import filecap as F, project as project_mod

URL = "https://cdn.jsdelivr.net/npm/mermaid@13.0.0/dist/mermaid.min.js"
SHA256 = "bf855332d909c8a5ec994c173e012110dea009ff1fc5d562cd736a76d4971bc5"
MAX_BYTES = 5 * 1024 * 1024
MAX_SECONDS = 15
RETRY_AFTER = 24 * 60 * 60  # after a failure the download waits a day
CHUNK = 256 * 1024
CACHE = "mermaid.min.js"
LEGACY_CHECKSUM = "mermaid.sha256"  # kept beside the cache before the pin; never used now
FAILED_AT = "mermaid.failed-at"


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _read(path):
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except OSError:
        return None


def _write(path, data):
    F.write_bytes(path, data)


def _drop(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _download(url=URL):
    """The whole download is bounded: at most 5 MB and at most 15 seconds."""
    req = urlrequest.Request(url, headers={"User-Agent": "project-board"})
    started = time.monotonic()
    out = bytearray()
    with urlrequest.urlopen(req, timeout=MAX_SECONDS) as answer:
        while True:
            chunk = answer.read(CHUNK)
            if not chunk:
                break
            out += chunk
            if len(out) > MAX_BYTES:
                raise RuntimeError("the download went over %d bytes" % MAX_BYTES)
            if time.monotonic() - started > MAX_SECONDS:
                raise RuntimeError("the download took longer than %d seconds" % MAX_SECONDS)
    return bytes(out)


def _valid(data):
    """Only bytes whose sha256 is exactly the pin count; read at call time so tests can re-pin."""
    if not data or len(data) > MAX_BYTES:
        return False
    return _digest(data) == SHA256


def _waited(failed_at):
    stamp = _read(failed_at)
    if not stamp:
        return False
    try:
        return time.time() - float(stamp.decode("ascii", "ignore").strip()) < RETRY_AFTER
    except ValueError:
        return False


def mermaid(found=None):
    """Make site/<slug>/lib/mermaid.min.js available; False when it cannot be had and checked."""
    found = found or project_mod.find(os.getcwd())
    if found is None:
        return False
    state_file = os.path.join(found.state_dir, CACHE)
    legacy = os.path.join(found.state_dir, LEGACY_CHECKSUM)
    failed_at = os.path.join(found.state_dir, FAILED_AT)
    site_file = os.path.join(found.site_dir, "lib", CACHE)
    _drop(legacy)  # the old checksum has no say since the hash is pinned
    data = _read(state_file)
    if data is not None and _valid(data):
        if _read(site_file) != data:
            _write(site_file, data)
        return True
    _drop(state_file)  # content that does not match the pin is deleted, never used
    _drop(site_file)
    if _waited(failed_at):
        return False
    try:
        data = _download()
    except Exception:
        _write(failed_at, repr(time.time()).encode("ascii") + b"\n")
        return False
    if not _valid(data):
        _write(failed_at, repr(time.time()).encode("ascii") + b"\n")
        return False
    _write(state_file, data)
    if _read(site_file) != data:
        _write(site_file, data)
    return True

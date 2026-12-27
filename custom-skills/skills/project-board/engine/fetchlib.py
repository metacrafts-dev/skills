"""Mermaid is fetched once, checked, cached in the state folder and copied into the site."""
import hashlib
import os
import tempfile
from urllib import request as urlrequest

from . import project as project_mod

URL = "https://cdn.jsdelivr.net/npm/mermaid@13.0.0/dist/mermaid.min.js"
SHA256 = ""  # pin here when known; an empty pin falls back to the checksum kept beside the cache


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _read(path):
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except OSError:
        return None


def _write(path, data):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=folder)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _download(url=URL):
    req = urlrequest.Request(url, headers={"User-Agent": "project-board"})
    with urlrequest.urlopen(req, timeout=15) as answer:
        return answer.read(4 * 1024 * 1024 + 1)


def _valid(data, checksum_path):
    """Check the content against the pinned sha256, or the checksum saved next to the cache."""
    if not data or len(data) > 4 * 1024 * 1024:
        return False
    digest = _digest(data)
    if SHA256:
        return digest == SHA256
    saved = _read(checksum_path)
    if saved:
        return digest == saved.decode("ascii", "ignore").strip()
    _write(checksum_path, (digest + "\n").encode("ascii"))
    return True


def mermaid(found=None):
    """Make site/<slug>/lib/mermaid.min.js available; False when it cannot be had and checked."""
    found = found or project_mod.find(os.getcwd())
    if found is None:
        return False
    state_file = os.path.join(found.state_dir, "mermaid.min.js")
    checksum = os.path.join(found.state_dir, "mermaid.sha256")
    site_file = os.path.join(found.site_dir, "lib", "mermaid.min.js")
    data = _read(state_file)
    if data is not None and _valid(data, checksum):
        if _read(site_file) != data:
            _write(site_file, data)
        return True
    try:
        data = _download()
    except Exception:
        return False
    if not _valid(data, checksum):
        return False
    _write(state_file, data)
    if _read(site_file) != data:
        _write(site_file, data)
    return True

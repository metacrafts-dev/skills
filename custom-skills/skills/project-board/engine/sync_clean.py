"""Cleaning secrets out of what a refresh reads, and keeping the visibility of the push destination."""
import hashlib, os
from . import project as P, safe

HIDDEN = "[hidden: looks like a secret]"


def sanitize_text(text):
    """One diagnostic string without URL logins and secrets."""
    if not isinstance(text, str):
        return text
    value = safe.no_login(text)
    cleaned, _hits = clean(value)
    return cleaned if isinstance(cleaned, str) else HIDDEN


def _fallback(obj):
    hits = []
    if isinstance(obj, str):
        found = safe.looks_secret(obj)
        if found:
            return HIDDEN, [found]
        return obj, []
    if isinstance(obj, list):
        out = []
        for item in obj:
            value, more = _fallback(item)
            out.append(value)
            hits.extend(more)
        return out, hits
    if isinstance(obj, dict):
        out = {}
        for key, item in obj.items():
            value, more = _fallback(item)
            out[key] = value
            hits.extend(more)
        return out, hits
    return obj, []


def clean(obj):
    fn = getattr(safe, "clean", None)
    if fn is not None:
        try:
            value, hits = fn(obj)
            return value, list(hits or [])
        except Exception:
            pass
    return _fallback(obj)


def clean_record(record):
    cleaned, hits = clean(record)
    return (cleaned if isinstance(cleaned, dict) else {}), hits


def clean_active(active):
    hits = []
    for source in active.values():
        if not isinstance(source, dict):
            continue
        facts, more = clean(source.get("facts"))
        source["facts"] = facts if isinstance(facts, dict) else {}
        hits.extend(more)
        note = source.get("note")
        if isinstance(note, str):
            cleaned, more = clean(note)
            source["note"] = cleaned if isinstance(cleaned, str) else ""
            hits.extend(more)
    return hits


def _address_hash(found):
    try:
        from . import access
        return access.address_hash(found)
    except Exception:
        return None


def update_visibility(found, active):
    """Write public and publicFor into the registration; an address change resets public to null.

    Facts collected before the address changed do not describe the new address: they are ignored
    and dropped, so the next refresh asks the source again.
    """
    path = os.path.join(found.home, "projects", found.id + ".json")
    record = P.read_json(path, None)
    if not isinstance(record, dict):
        return
    current = _address_hash(found)
    old_for = record.get("publicFor")
    changed = False
    moved = old_for != current
    if moved:
        if record.get("public") is not None:
            record["public"] = None
            changed = True
        if current is not None or "publicFor" not in record or record.get("publicFor") is not None:
            record["publicFor"] = current
            changed = True
        if record.get("visibilityAt") is not None:
            record["visibilityAt"] = None
            changed = True
    source = active.get("github") if isinstance(active.get("github"), dict) else None
    fresh = isinstance(source, dict) and source.get("_fresh") is True
    if isinstance(source, dict):
        known_for = source.get("for")
        same_address = known_for is None or known_for == current
        if moved and not fresh:
            try:
                from . import sync_sources
                sync_sources.forget(found, "github")
            except Exception:
                pass
        elif fresh and source.get("ok", True) and isinstance(source.get("facts"), dict) and same_address:
            private = source["facts"].get("private")
            if isinstance(private, bool):
                public = not private
                if record.get("public") != public:
                    record["public"] = public
                    changed = True
                if record.get("publicFor") != current:
                    record["publicFor"] = current
                    changed = True
                stamp = P.now()
                if record.get("visibilityAt") != stamp:
                    record["visibilityAt"] = stamp
                    changed = True
                if record.get("visibilityError") is not None:
                    record["visibilityError"] = None
                    changed = True
    if changed:
        P.write_json(path, record)

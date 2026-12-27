"""The architecture page data: layers of components and the steps of their parts that count (guides/page-data.md `architecture`). Pure."""

try:
    from engine import combine_parts as P, combine_rows as R
except ImportError:  # the engine started from inside its own folder
    import combine_parts as P, combine_rows as R


def step_counts(step, ctx):
    """counted: None for a step that only plans; True when it is done and its ticket is not known to be
    not completed (open, or closed as not planned or duplicate); a ticket nobody knows counts as today."""
    if step.get("plan") is True:
        return None
    if not step.get("done"):
        return False
    issue = ctx["issues"].get(P.number(step.get("ticket")))
    if issue is None:
        return True
    return (str(issue.get("state") or "").lower() == "closed"
            and str(issue.get("reason") or "").lower() not in ("not_planned", "duplicate"))


def _docs(comp, ctx):
    """The documents of a component as links: label = file name, url from the helper that builds a document link."""
    out = []
    for text in P.seq(comp.get("docs")):
        ref, colon, path = str(text).partition(":")
        if not colon or not ref.strip() or not path.strip():
            continue
        url = R.doc_url({"ref": ref.strip(), "path": path.strip()}, ctx)
        label = P.base(path)
        if label:
            out.append({"label": label, "url": url})
    return out


def _component(comp, by_id, ctx, risks):
    """One component of page-data.md `architecture`: the counted steps of its parts, each part once."""
    parts, seen, done, total = [], set(), 0, 0
    for pid in P.seq(comp.get("parts")):
        pid = str(pid)
        row = by_id.get(pid)
        if row is None:
            risks.append({"what": "The architecture names a part that is not in the record",
                          "why": "%s: %s" % (comp.get("name") or comp.get("id"), pid), "label": None, "url": None})
            continue
        if pid in seen:
            continue
        seen.add(pid)
        parts.append(pid)
        for step in row.get("steps") or []:
            if step.get("counted") is None:
                continue
            total += 1
            if step.get("counted") is True:
                done += 1
    return {"id": comp.get("id"), "name": comp.get("name") or comp.get("id"), "what": comp.get("what"),
            "inUse": comp.get("inUse") is True, "done": done, "total": total,
            "percent": done * 100 // total if total else None, "parts": parts, "docs": _docs(comp, ctx)}


def _open_tickets(rows, ctx):
    """One risk for every step that is done while its ticket is still open."""
    out = []
    for row in rows:
        record = ctx["parts"].get(row.get("id")) or {}
        tickets = {str(s.get("name")): s.get("ticket") for s in P.listing(record.get("steps"))}
        for step in row.get("steps") or []:
            if step.get("state") != "done" or step.get("counted") is not False:
                continue
            link = P.ticket_link(P.number(tickets.get(str(step.get("name")))), ctx) or {}
            out.append({"what": "A finished step has a ticket that is not completed",
                        "why": "%s: %s" % (row.get("name"), step.get("name")),
                        "label": link.get("label"), "url": link.get("url")})
    return out


def architecture_rows(settings, rows, ctx):
    """page-data.md `architecture`: (layers, risks); rows are the finished part rows of the page."""
    by_id = {row.get("id"): row for row in rows if isinstance(row, dict)}
    risks = _open_tickets(rows, ctx)
    layers = []
    for layer in P.listing(settings.get("architecture")) if isinstance(settings, dict) else []:
        comps = [_component(comp, by_id, ctx, risks) for comp in P.listing(layer.get("components"))]
        layers.append({"id": layer.get("id"), "name": layer.get("name") or layer.get("id"), "components": comps})
    return layers, risks

"""gh GraphQL for the GitHub adapter: the queries, the call, and what a failure says in short."""
import datetime
import json
import re

from . import project as pj, safe


def clean(text):
    """One line without a password in a URL or secret, at most 300 characters."""
    line = safe.no_login(" ".join(str(text or "").split()))
    cleaned, _hits = safe.clean(line)
    line = cleaned if isinstance(cleaned, str) else line
    return line[:300]


def number(value):
    """12, "12" and "#12" -> 12; anything else -> None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    match = re.match(r"^#?(\d+)$", str(value).strip())
    return int(match.group(1)) if match else None


def when(text):
    """ISO text -> a datetime that can be compared; anything unreadable -> None."""
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        moment = datetime.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=datetime.timezone.utc)


def short(text):
    """What a failure of gh is called on the page: a few words, never the whole message."""
    low = clean(text).lower()
    if not low:
        return "gh failed"
    if "not logged in" in low or "authentication" in low or "gh auth login" in low or "gh_token" in low:
        return "gh is not logged in"
    if "rate limit" in low:
        return "rate limit reached"
    if "not found" in low or "could not resolve to" in low:
        return "not found"
    return low[:160]


def issue_sel(flags):
    extra = (" parent { number }" if flags.get("parent") else "") + (" blockedBy(first: 50) { nodes { number state } }" if flags.get("blockedBy") else "")
    return "number title state stateReason labels(first: 20) { nodes { name } } createdAt updatedAt closedAt url body" + extra


def pr_sel():
    return ("number title state isDraft headRefName createdAt updatedAt mergedAt mergeCommit { oid } url body "
            "closingIssuesReferences(first: 20) { nodes { number } }")


def first_query(flags):
    issue, pr = issue_sel(flags), pr_sel()
    return ("query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { visibility url "
            "issues(first: 100, states: OPEN, orderBy: {field: UPDATED_AT, direction: DESC}) { pageInfo { hasNextPage endCursor } nodes { " + issue + " } } "
            "openPrs: pullRequests(first: 50, states: OPEN, orderBy: {field: UPDATED_AT, direction: DESC}) { nodes { " + pr + " } } "
            "mergedPrs: pullRequests(first: 50, states: MERGED, orderBy: {field: UPDATED_AT, direction: DESC}) { nodes { " + pr + " } } "
            "closedIssues: issues(first: 50, states: CLOSED, orderBy: {field: UPDATED_AT, direction: DESC}) { nodes { " + issue + " } } } }")


def issues_page_query(flags):
    return ("query($owner: String!, $name: String!, $after: String) { repository(owner: $owner, name: $name) { "
            "issues(first: 100, after: $after, states: OPEN, orderBy: {field: UPDATED_AT, direction: DESC}) { pageInfo { hasNextPage endCursor } nodes { "
            + issue_sel(flags) + " } } } }")


def missing_query(numbers, flags):
    issue, pr = issue_sel(flags), pr_sel()
    fields = ["i%d: issue(number: %d) { %s }" % (n, n, issue) for n in numbers]
    fields += ["p%d: pullRequest(number: %d) { %s }" % (n, n, pr) for n in numbers]
    return "query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { " + " ".join(fields) + " } }"


def call(project, query, variables):
    args = ["api", "graphql", "-f", "query=" + query]
    for key, value in variables.items():
        args.extend(["-f", "%s=%s" % (key, value)])
    out = pj.run("gh", args, timeout=20)
    if not out or not str(out).strip():
        raise RuntimeError("gh returned no answer")
    try:
        return json.loads(out)
    except ValueError:
        raise RuntimeError("gh returned invalid JSON")


def unknown_fields(payload):
    """The optional fields this server does not know, among those we asked for."""
    errors = payload.get("errors") if isinstance(payload, dict) else None
    text = " ".join(str(error.get("message", "")) if isinstance(error, dict) else str(error) for error in errors or []).lower()
    hint = r"unknown|doesn'?t exist|does not exist|cannot query field|undefined|not supported|not known|no field|unrecognized"
    dropped = []
    if re.search(r"\bblockedby\b", text) and re.search(hint, text):
        dropped.append("blockedBy")
    if re.search(r"\bparent\b", text) and re.search(hint, text):
        dropped.append("parent")
    return dropped


def raise_errors(payload, allow_missing=False):
    errors = payload.get("errors") if isinstance(payload, dict) else None
    if not errors:
        return
    keep = []
    for error in errors:
        message = str(error.get("message", "")) if isinstance(error, dict) else str(error)
        low = message.lower()
        if allow_missing and ("could not resolve to a" in low or "not found" in low):
            continue
        keep.append(message)
    if keep:
        raise RuntimeError("gh graphql: " + clean("; ".join(keep)))


def run_query(project, build, variables, flags, notes, allow_missing=False):
    """Send a query; when the server does not know an optional field, note it and send the query again without it."""
    for _ in range(3):
        payload = call(project, build(flags), variables)
        dropped = [field for field in unknown_fields(payload) if flags.get(field)]
        if dropped:
            for field in dropped:
                notes.append(field + " is not known to the server")
            flags["parent"] = flags["blockedBy"] = False
            continue
        raise_errors(payload, allow_missing)
        return payload
    raise_errors(payload, allow_missing)
    return payload

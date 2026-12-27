"""Push destination guard, visibility, roots and push permission (guides/design.md, sections 2 and 7)."""
import hashlib, os
from . import clock, project as P

VISIBILITY_MINUTES = 30
MANY_ADDRESSES = "the remote has more than one push address"
REWRITTEN = "git settings (url.*.insteadOf) would change the push address a second time"


def push_remote(project):
    names = P.git(project, "remote", check=False).split()
    if not names:
        return None
    return "origin" if "origin" in names else sorted(names)[0]


def _rewritten_again(project, address):
    """Would git push to another place than this address? It applies its url.*.insteadOf rules once more."""
    rules = P.git(project, "config", "-z", "--get-regexp", r"^url\..*\.(push)?insteadof$", check=False)
    for rule in rules.split("\0"):
        key, _, start = rule.partition("\n")
        if rule and address.startswith(start):  # git applies a rule with an empty value to every address
            if key[len("url."):key.rindex(".")] + address[len(start):] != address:
                return True
    return False


def push_address(project):
    """(address, why): THE push address, the one line of `git remote get-url --push --all`;
    (None, reason) when there is none, more than one, it cannot be read, or git would rewrite it again."""
    remote = push_remote(project)
    if not remote:
        return None, "there is no remote"
    lines = P.git(project, "remote", "get-url", "--push", "--all", remote, check=False).strip().splitlines()
    urls = [line.strip() for line in lines if line.strip()]
    if not urls:
        return None, "there is no remote push address"
    if len(urls) > 1:
        return None, MANY_ADDRESSES
    if _rewritten_again(project, urls[0]):
        return None, REWRITTEN
    return urls[0], ""


def push_url(project):
    """The address git would really push to, or None when there is not exactly one."""
    return push_address(project)[0]


def address_hash(project):
    url = push_url(project)
    return hashlib.sha256(url.encode("utf-8")).hexdigest() if url else None


def _stale(text):
    """Visibility older than the window, unreadable, or from a clock that jumped: ask again."""
    return clock.age(text, P.now()) > VISIBILITY_MINUTES * 60


def _record_path(project):
    return os.path.join(project.home or P.paths()["home"], "projects", project.id + ".json")


def _record(project):
    data = P.read_json(_record_path(project), None)
    return dict(data) if isinstance(data, dict) else {}


def _forget(project, name):
    try:
        from . import sync_sources
        sync_sources.forget(project, name)
    except Exception:
        pass


def _gh_facts(facts):
    if not isinstance(facts, dict):
        return None
    gh = facts.get("github") if isinstance(facts.get("github"), dict) else (facts if "private" in facts else None)
    if not isinstance(gh, dict):
        return None
    for key in ("pushFor", "addressHash", "address"):
        value = gh.get(key)
        if isinstance(value, str) and value:
            return gh, value
    return gh, None


def refresh_visibility(project, facts=None):
    """Bind visibility to the present push address; ask again when private info is older than 30 minutes."""
    record = _record(project)
    if not record:
        return
    current = address_hash(project)
    old_for = record.get("publicFor")
    moved = old_for != current
    changed = False
    if moved:
        if record.get("public") is not None:
            record["public"] = None
            changed = True
        if record.get("publicFor") != current:
            record["publicFor"] = current
            changed = True
        if record.get("visibilityAt") is not None:
            record["visibilityAt"] = None
            changed = True
        if record.get("visibilityError") is not None:
            record["visibilityError"] = None
            changed = True
    gh = _gh_facts(facts)
    accepted = False
    if gh is not None:
        data, for_hash = gh
        if (for_hash is None or for_hash == current) and isinstance(data.get("private"), bool):
            public = not data["private"]
            record["public"] = public
            record["publicFor"] = current
            record["visibilityAt"] = P.now()
            record["visibilityError"] = None
            changed = accepted = True
    if not accepted:
        if moved:
            _forget(project, "github")
        if record.get("public") is False and record.get("publicFor") == current:
            if _stale(record.get("visibilityAt")):
                ok, result, why = ask_github(project)
                if ok and isinstance(result, dict) and isinstance(result.get("private"), bool):
                    record["public"] = not result["private"]
                    record["publicFor"] = current
                    record["visibilityAt"] = P.now()
                    record["visibilityError"] = None
                    changed = True
                else:
                    record["visibilityError"] = why or "GitHub gave no answer"
                    changed = True
    if changed:
        P.write_json(_record_path(project), record)


def ask_github(project):
    """Ask the GitHub adapter again for this exact push address; (ok, facts, why)."""
    from . import sync_sources as S, store as store_mod, sync_clean
    try:
        record = store_mod.Store(project).all()
    except Exception:
        record = {}
    board = record.get("board.json") if isinstance(record.get("board.json"), dict) else {}
    parts = [record[path] for path in sorted(record) if path.startswith("parts/") and isinstance(record[path], dict)]
    mod = next((item for item in S.adapters() if S._name(item) == "github"), None)
    if mod is None:
        return False, None, "GitHub is not set up"
    raw = (board.get("adapters") or {}).get("github") if isinstance(board.get("adapters"), dict) else {}
    cfg = S.settings(board, raw if isinstance(raw, dict) else {}, "github", parts)
    old = S._read_source(project, "github")
    try:
        if not bool(mod.detect(project, cfg)):
            return False, None, "GitHub is not set up"
        facts = mod.collect(project, cfg, old.get("facts") if old else None)
        if not isinstance(facts, dict):
            raise ValueError("facts must be a dict")
    except BaseException as exc:
        why = sync_clean.sanitize_text(str(exc) or exc.__class__.__name__)
        return False, None, why
    note = facts.get("note") if isinstance(facts.get("note"), str) else ""
    source = {"facts": facts, "at": P.now(), "ok": True, "note": sync_clean.sanitize_text(note), "for": address_hash(project)}
    S._write_source(project, "github", source)
    return True, facts, ""


def may_push(project):
    """(True, "") only for exactly one address: private and checked within 30 minutes, or an allowance naming its hash."""
    address, why = push_address(project)
    if address is None:
        return False, why or "there is no remote push address"
    current = hashlib.sha256(address.encode("utf-8")).hexdigest()
    record = _record(project)
    public = record.get("public")
    if public is True:
        return False, "the project is public"
    entry = {}
    try:
        from . import access
        entry = access._allow_entry(project.id)
    except Exception:
        pass
    if entry.get("push") == current:
        return True, ""
    if public is not False or record.get("publicFor") != current:
        return False, "it is unknown whether this project is public"
    if _stale(record.get("visibilityAt")):
        error = record.get("visibilityError")
        if isinstance(error, str) and error.strip():
            return False, "the visibility could not be asked again: %s" % error
        return False, "the visibility was not checked in the last 30 minutes and could not be asked again"
    return True, ""


def roots_detail(project):
    """(roots, reason): root commits of mainRef, else of the remote default branch, else HEAD."""
    from . import store as store_mod
    main_ref = None
    try:
        data = store_mod.Store(project).read("board.json")
        if isinstance(data, dict) and isinstance(data.get("mainRef"), str) and data["mainRef"].strip():
            main_ref = data["mainRef"].strip()
    except Exception:
        pass
    candidates = []
    if main_ref:
        candidates.append(main_ref)
    remote = push_remote(project)
    if remote:
        ref = P.git(project, "symbolic-ref", "--quiet", "refs/remotes/%s/HEAD" % remote, check=False).strip()
        if ref.startswith("refs/remotes/%s/" % remote):
            candidates.append(ref)
    head_ref = P.git(project, "symbolic-ref", "--quiet", "--short", "HEAD", check=False).strip()
    if head_ref not in ("board", "project-board") and not head_ref.startswith("project-board/"):
        candidates.append("HEAD")
    for candidate in candidates:
        tail = candidate.rstrip("/").rsplit("/", 1)[-1]
        if candidate in ("board", "project-board", "refs/heads/board", "refs/heads/project-board"):
            continue
        if candidate.startswith(("refs/project-board/", "project-board/")):
            continue
        if candidate.startswith("refs/remotes/") and tail in ("board", "project-board"):
            continue
        if candidate == "HEAD":
            head_sha = P.git(project, "rev-parse", "--verify", "--quiet", "HEAD^{commit}", check=False).strip()
            if head_sha and any(P.git(project, "rev-parse", "--verify", "--quiet", ref, check=False).strip() == head_sha
                                for ref in ("refs/heads/board", "refs/heads/project-board")):
                continue
        attempts = [candidate]
        if "/" in candidate and not candidate.startswith("refs/"):
            bits = candidate.split("/", 1)
            attempts += ["refs/remotes/" + candidate, "refs/project-board/heads/" + bits[1]]
        sha = ""
        for attempt in attempts:
            sha = P.git(project, "rev-parse", "--verify", "--quiet", attempt + "^{commit}", check=False).strip()
            if sha:
                break
        if not sha:
            continue
        out = P.git(project, "rev-list", "--max-parents=0", sha, check=False, timeout=10)
        roots = [line.strip() for line in out.split() if line.strip()][:5]
        if roots:
            return roots, ""
    return [], "no root commits of the main branch could be read"

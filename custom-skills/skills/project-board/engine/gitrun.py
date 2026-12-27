"""Running git without repository hooks, filesystem monitors, maintenance or inherited GIT_* variables."""
import os, re, subprocess

GIT_SAFE = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
            "-c", "gc.auto=0", "-c", "maintenance.auto=false")
_FILTER_NAME = re.compile(r"^[A-Za-z0-9._-]+$")


def clean_env(extra=None):
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    if extra: env.update({str(key): str(value) for key, value in extra.items()})
    return env


def kwargs(timeout=20, input=None, env=None):
    values = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": timeout}
    if env is not None: values["env"] = env
    if input is None: values["stdin"] = subprocess.DEVNULL
    else: values["input"] = input
    return values


def run_git(cwd, args, input=None, env=None, timeout=20):
    command = ["git", "-C", cwd] + list(GIT_SAFE) + [str(a) for a in args]
    return subprocess.run(command, **kwargs(timeout, input, clean_env(env)))


def _filter_args(text, failed):
    """(True, -c overrides) from a `config --get-regexp ^filter.` answer; a failed question or an unsafe
    filter name gives (False, []): the working state stays unknown, never clean."""
    names, unsafe = [], False
    for line in (text or "").splitlines():
        key = line.split(None, 1)[0] if line.strip() else ""
        if not key.startswith("filter."):
            continue
        rest = key[len("filter."):]
        if "." not in rest:
            continue
        name = rest.rsplit(".", 1)[0]
        if not _FILTER_NAME.fullmatch(name):
            unsafe = True
        elif name not in names:
            names.append(name)
    if unsafe or failed:
        return (False, [])
    args = ["-c", "diff.external=", "-c", "core.sshCommand="]
    for name in names:
        args += ["-c", "filter.%s.clean=" % name, "-c", "filter.%s.smudge=" % name,
                 "-c", "filter.%s.process=" % name, "-c", "filter.%s.required=false" % name]
    return (True, args)


def filter_config(project):
    """(-c overrides for repository filters, False when the question failed or a name is unsafe), read once per refresh."""
    cwd = project.repo if project.repo and os.path.isdir(project.repo) else (project.common or project.repo or ".")
    failed = False
    try:
        result = subprocess.run(["git", "-C", cwd] + list(GIT_SAFE) + ["config", "--get-regexp", r"^filter\."],
                                **kwargs(5, None, clean_env()))
        text = result.stdout if result.returncode in (0, 1) else ""
        failed = result.returncode not in (0, 1)
    except (OSError, subprocess.TimeoutExpired):
        text, failed = "", True
    return _filter_args(text, failed)


def worktree_config(path, timeout=5):
    """The filters of one working folder, asked with the `--worktree` scope included for its config.worktree;
    a failed or timed-out question counts as unsafe, so the working state stays unknown."""
    failed = False
    try:
        result = subprocess.run(["git", "-C", path] + list(GIT_SAFE)
                                + ["config", "--worktree", "--get-regexp", r"^filter\."],
                                **kwargs(timeout, None, clean_env()))
        text = result.stdout if result.returncode in (0, 1) else ""
        failed = result.returncode not in (0, 1)
    except (OSError, subprocess.TimeoutExpired):
        text, failed = "", True
    return _filter_args(text, failed)

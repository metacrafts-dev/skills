"""Running git without repository hooks, filesystem monitors, maintenance or inherited GIT_* variables."""
import os, subprocess

GIT_SAFE = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
            "-c", "gc.auto=0", "-c", "maintenance.auto=false")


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

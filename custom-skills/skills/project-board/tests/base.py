"""Shared test fixture: throwaway git repositories and isolated paths."""
import os
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import unittest

SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOARD = os.path.join(SKILL_ROOT, "board")


def fake(*parts):
    return "".join(str(part) for part in parts)


def _force_remove(func, path, exc_info):
    try:
        os.chmod(path, stat.S_IWUSR | stat.S_IRUSR | stat.S_IXUSR)
        func(path)
    except OSError:
        pass


class BoardTest(unittest.TestCase):
    def setUp(self):
        self._saved_env = os.environ.copy()
        self.root = tempfile.mkdtemp(prefix="project-board-test-")
        self.tmp = self.root
        self.home = os.path.join(self.root, "home")
        self.bin = os.path.join(self.root, "bin")
        self.units = os.path.join(self.root, "units")
        self.inbox = os.path.join(self.root, "inbox")
        self.config = os.path.join(self.root, "config")
        self.user_home = os.path.join(self.root, "user-home")
        os.environ.update({
            "PROJECT_BOARD_HOME": self.home,
            "PROJECT_BOARD_BIN": self.bin,
            "PROJECT_BOARD_UNITS": self.units,
            "PROJECT_BOARD_INBOX": self.inbox,
            "PROJECT_BOARD_CONFIG": self.config,
            "PROJECT_BOARD_USER_HOME": self.user_home,
            "PROJECT_BOARD_DRY": "1",
        })
        os.environ.pop("PROJECT_BOARD_BY", None)
        self._repos = 0
        self._worktrees = 0

    def _kill_strays(self):
        """End every other process that still lives in this test's folder: a refresh started in the background,
        the children of a sync that was killed. They would write into a folder that is about to go."""
        root = os.path.realpath(self.root)
        me = os.getpid()
        for _round in range(3):
            killed = False
            try:
                names = os.listdir("/proc")
            except OSError:
                return
            for name in names:
                if not name.isdigit() or int(name) == me:
                    continue
                pid = int(name)
                try:
                    cwd = os.readlink("/proc/%d/cwd" % pid)
                    with open("/proc/%d/cmdline" % pid, "rb") as handle:
                        cmd = os.fsdecode(handle.read())
                except OSError:
                    continue
                cwd = os.path.realpath(cwd[:-10] if cwd.endswith(" (deleted)") else cwd)
                if cwd == root or cwd.startswith(root + os.sep) or root in cmd:
                    try:
                        os.kill(pid, signal.SIGKILL)
                        killed = True
                    except OSError:
                        pass
            if not killed:
                return
            time.sleep(0.05)

    def tearDown(self):
        self._kill_strays()
        os.environ.clear()
        os.environ.update(self._saved_env)
        if os.path.exists(self.root):
            shutil.rmtree(self.root, onerror=_force_remove)
        super().tearDown()

    def _git(self, cwd, *args, input=None):
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env["GIT_OPTIONAL_LOCKS"] = "0"
        kwargs = {
            "cwd": cwd,
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": env,
            "timeout": 20,
        }
        if input is None:
            kwargs["stdin"] = subprocess.DEVNULL
        else:
            kwargs["input"] = input
        result = subprocess.run(["git"] + [str(arg) for arg in args], **kwargs)
        if result.returncode != 0:
            raise RuntimeError("git %s failed: %s" % (" ".join(map(str, args)), result.stderr))
        return result.stdout

    def repo(self, name="demo", remote=True):
        self._repos += 1
        number = self._repos
        parent = os.path.join(self.root, "repos", str(number))
        path = os.path.join(parent, name)
        os.makedirs(parent, exist_ok=True)
        os.makedirs(path, exist_ok=True)
        self._git(path, "init", "-q")
        self._git(path, "symbolic-ref", "HEAD", "refs/heads/main")
        self._git(path, "config", "user.name", "Board Test")
        self._git(path, "config", "user.email", "board-test@localhost")
        self._git(path, "config", "commit.gpgsign", "false")
        with open(os.path.join(path, "README.md"), "w", encoding="utf-8") as handle:
            handle.write("# %s\n" % name)
        self._git(path, "add", "README.md")
        self._git(path, "commit", "-q", "-m", "first")
        if remote:
            remote_path = os.path.join(self.root, "remotes", "%d-%s.git" % (number, name))
            os.makedirs(os.path.dirname(remote_path), exist_ok=True)
            self._git(os.path.dirname(remote_path), "init", "-q", "--bare", remote_path)
            self._git(remote_path, "symbolic-ref", "HEAD", "refs/heads/main")
            self._git(path, "remote", "add", "origin", remote_path)
            self._git(path, "push", "-q", "-u", "origin", "main")
        return path

    def worktree(self, repo, branch):
        self._worktrees += 1
        folder = branch.replace("/", "-")
        parent = os.path.join(self.root, "worktrees")
        os.makedirs(parent, exist_ok=True)
        path = os.path.join(parent, "%d-%s" % (self._worktrees, folder))
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env["GIT_OPTIONAL_LOCKS"] = "0"
        check = subprocess.run(
            ["git", "-C", repo, "show-ref", "--verify", "--quiet", "refs/heads/" + branch],
            capture_output=True, timeout=20, env=env,
        )
        if check.returncode == 0:
            self._git(repo, "worktree", "add", "-q", path, branch)
        else:
            self._git(repo, "worktree", "add", "-q", "-b", branch, path)
        return path

    def systemctl_calls(self, words):
        """How often dry.log shows systemctl with that many words; everybody but root adds --user."""
        with open(os.path.join(self.home, "dry.log"), encoding="utf-8") as handle:
            return handle.read().count("systemctl %d" % (words + (os.geteuid() != 0)))

    def board(self, *args, cwd=None, input=None):
        if cwd is None:
            cwd = self.root
        kwargs = {
            "cwd": cwd,
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": 20,
        }
        if input is None:
            kwargs["stdin"] = subprocess.DEVNULL
        else:
            kwargs["input"] = input
        result = subprocess.run([BOARD] + [str(arg) for arg in args], **kwargs)
        return result.returncode, ((result.stdout or "") + (result.stderr or "")).strip()


BoardTest.fake = staticmethod(fake)

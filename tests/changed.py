"""Run only the tests that use what you changed; run everything once at the end.

    python tests/changed.py            the tests that use the files changed since origin/main
    python tests/changed.py --list     show the choice and the firmware builds, run nothing
    python tests/changed.py --full     the whole suite (end of a long job, before a merge)
    python tests/changed.py --base X   compare with the branch X instead
    python tests/changed.py --since X  only what changed after the state X, which a passed run prints

"Changed" means committed on this branch, edited or new. A test uses a file when it imports it,
names it in a string ("firmware/logger/logger.ino", "pv_log_logic.c") or names a folder it is
in, directly or through the modules it imports. A changed source file that no test names runs the
whole suite; documents, pictures and bench sketches that no test names run nothing.
"""
import argparse
import ast
import fnmatch
import functools
import importlib.util
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOCS = (".md", ".txt", ".png", ".jpg", ".svg", ".pdf", ".docx", ".tex", ".bib", ".drawio")
QUIET = ("docs/", "handover/", "paper/", ".claude/", ".git", "tests/", "firmware/tests/")
EVERYTHING = {"tests/conftest.py", "pytest.ini", "requirements.txt", "requirements-lock.txt"}


def git(*args):
    r = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=ROOT, capture_output=True,
                       text=True, encoding="utf-8")
    return r.stdout.splitlines() if r.returncode == 0 else []


def changed_files(base, since=None):
    """Files that differ from `since`, or from where this branch left `base`; None if git can't tell."""
    start = git("rev-parse", "-q", "--verify", since + "^{commit}") if since else git("merge-base", base, "HEAD")
    if not start:
        return None
    return sorted(set(git("diff", "--name-only", start[0]))
                  | set(git("ls-files", "--others", "--exclude-standard")))


class Uses:
    """Which repo files each file uses."""

    def __init__(self, files):
        self.files = set(files)
        self.by_name, self.by_dir = {}, {}
        for f in self.files:
            parts = f.split("/")
            for i in range(len(parts)):
                self.by_name.setdefault("/".join(parts[i:]), set()).add(f)
            for i in range(1, len(parts)):
                self.by_dir.setdefault("/".join(parts[:i]), set()).add(f)

    def module(self, name):
        parts = name.split(".")
        packages = ["/".join(parts[:i]) + "/__init__.py" for i in range(1, len(parts) + 1)]
        return self.files.intersection(packages + ["/".join(parts) + ".py"])

    def named(self, text):
        """Files a string names: a file name or path, a pattern ("*.bat"), or a folder ("export/c")."""
        s = text.replace("\\", "/").strip("/")
        if not s or len(s) > 200 or " " in s:
            return set()
        if "*." in s and "/" not in s:
            return {f for f in self.files if fnmatch.fnmatch(f.rsplit("/", 1)[-1], s)}
        if "." in s.rsplit("/", 1)[-1] and s in self.by_name:
            return self.by_name[s]
        return self.by_dir.get(s, set()) if "/" in s else set()

    @functools.lru_cache(maxsize=None)
    def direct(self, f):
        path = ROOT / f
        if not path.is_file():
            return frozenset()
        out = set()
        if f.endswith(".py"):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except SyntaxError:
                return frozenset()
            for n in ast.walk(tree):
                if isinstance(n, ast.Import):
                    for a in n.names:
                        out |= self.module(a.name)
                elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
                    out |= self.module(n.module)
                    for a in n.names:
                        out |= self.module(f"{n.module}.{a.name}")
                elif isinstance(n, ast.Constant) and isinstance(n.value, str):
                    out |= self.named(n.value)
        elif f.endswith((".c", ".h", ".cpp", ".ino")):
            for inc in re.findall(r'#include\s+"([^"]+)"', path.read_text(encoding="utf-8", errors="replace")):
                out |= self.by_name.get(inc, set())
        return frozenset(out - {f})

    def closure(self, f):
        seen, todo = {f}, [f]
        while todo:
            new = self.direct(todo.pop()) - seen
            seen |= new
            todo += new
        return seen


def choose(changed):
    """(test files to run, reason) - or (None, reason) for the whole suite."""
    for f in changed:
        if f in EVERYTHING:
            return None, f"{f} affects every test"
    uses = Uses(set(git("ls-files")) | set(git("ls-files", "--others", "--exclude-standard")) | set(changed))
    tests = sorted(f for f in uses.files if re.fullmatch(r"tests/test_\w+\.py", f) and (ROOT / f).is_file())
    closures = {t: uses.closure(t) for t in tests}
    run = set()
    for f in changed:
        hit = {t for t, used in closures.items() if f in used}
        if not hit and not f.lower().endswith(DOCS) and not f.startswith(QUIET):
            return None, f"no test names {f}, so this cannot be narrowed safely"
        run |= hit
    return sorted(run), f"{len(changed)} changed file(s), {len(run)} of {len(tests)} test files use them"


def builds(changed):
    """The firmware builds worth running for these files."""
    fw = [f for f in changed if f.startswith(("firmware/", "export/c/")) and f.endswith((".c", ".cpp", ".h", ".ino", ".yaml"))]
    picks = set()
    for f in fw:
        if f.startswith("firmware/tests/"):
            picks.add(f.split("/")[2])
        elif f.startswith(("firmware/hello_nasim/", "firmware/nasim_replay/")):
            picks.add(f.split("/")[1])
        else:
            picks.add("logger")
    return [f"python firmware/build_all.py {p}" for p in sorted(picks)]


def pytest(files):
    cmd = [sys.executable, "-m", "pytest", "-q", *files]
    workers = min(4, os.cpu_count() or 1)
    if workers > 1 and len(files) != 1 and importlib.util.find_spec("xdist"):
        cmd += ["-n", str(workers), "--dist", "loadfile"]
    return subprocess.run(cmd, cwd=ROOT).returncode


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--since")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--full", action="store_true")
    a = ap.parse_args()
    changed = changed_files(a.base, a.since)
    if changed is None and not a.full:
        sys.exit(f"cannot compare with {a.since or a.base}: run `git fetch`, or give another --base")
    files, why = (None, "asked for everything") if a.full else choose(changed)
    print(why)
    for b in builds(changed or []):
        print("firmware changed: " + ("python firmware/build_all.py" if a.full else b))
        if a.full:
            break
    if files is None:
        print("-> the whole suite")
    else:
        print("\n".join("  " + f for f in files) or "-> no test needed")
    if a.list or files == []:
        return 0
    state = (git("stash", "create") or git("rev-parse", "HEAD"))[0][:12]   # records the files, changes nothing
    code = pytest(files or [])
    if code == 0:
        print(f"passed; after your next change: python tests/changed.py --since {state}")
    return code


if __name__ == "__main__":
    sys.exit(main())

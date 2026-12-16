"""Offline status by default. Verify, package a reviewed index, then explicitly publish."""
import argparse
import hashlib
import json
import math
import platform
from importlib import metadata
from zipfile import ZipFile
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]
REPO = "NoOneAhead/AI-EDA"
HOST = "github.com"
MAIN = "refs/heads/main"
URLS = {prefix + REPO + suffix for prefix in (
    "https://github.com/", "git@github.com:", "ssh://git@github.com/"
) for suffix in ("", ".git")}


def need(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def local(root, name):
    """Do not follow links or resolve parent components in a supplied manifest."""
    p = root / name
    need(name and "\\" not in name and ":" not in name and not Path(name).is_absolute()
         and ".." not in Path(name).parts and name == Path(name).as_posix()
         and p.resolve() == p and p.is_relative_to(root), "unsafe path")
    return p


def version(root):
    v = tomllib.loads((root / "Cargo.toml").read_text("utf8"))["package"]["version"]
    need(re.fullmatch(r"0\.\d+\.0", v), "unexpected Cargo version")
    return v


def schedule(root, batch):
    """Replay the two pipeline_047 dependency graphs, including the CPU split."""
    jobs = batch["rows"]
    name = [r["task"] for r in jobs]
    shared = "history features delivery matrices precision ports".split()
    split = name == shared + ["legacy_field", "peers", "primary"]
    need(split or name == shared + ["field"], "incomplete release schedule")
    need(type(batch["history_cap"]) is int and 3 <= batch["history_cap"] <= 6
         and type(batch["matrix_cap"]) is int and 1 <= batch["matrix_cap"] <= 4,
         "release worker limits")
    columns = {"task", "begin", "finish"} | ({"cpus"} if split else set())
    duration = batch["seconds"]
    rows = {r["task"]: r for r in jobs}
    for row in jobs:
        need(set(row) == columns and all(type(v) in (int, float) and math.isfinite(v)
             for v in (duration, row["begin"], row["finish"]))
             and 0 <= row["begin"] < row["finish"] <= duration, "release job timing")
        need(sum(t["begin"] <= row["begin"] < t["finish"] for t in jobs) <= 4, "pool exceeded")
    need(all(rows["history"]["finish"] <= rows[n]["begin"] for n in shared[3:])
         and rows["ports"]["finish"] <= jobs[6]["begin"], "release job order")
    if split:
        need(tuple(map(int, batch["version"].split("."))) >= (0, 63, 0)
             and max(t["finish"] for t in jobs[:7]) <= rows["peers"]["begin"]
             and rows["primary"]["begin"] <= rows["peers"]["begin"], "peers started too early")
        budget = json.loads((root / "examples/acceptance/public.json").read_bytes())
        count = budget["common"]["budget"]["logical_cpus"]
        first, rest = rows["primary"]["cpus"], rows["peers"]["cpus"]
        need(all(isinstance(t["cpus"], list) and all(type(n) is int and n >= 0 for n in t["cpus"])
                 for t in jobs) and type(count) is int and len(first) == count > 0
             and len(rest) >= count and first + rest == sorted(set(first + rest))
             and all(t["cpus"] == rest for t in jobs[:-1]), "invalid CPU partition")


def rust_logs(root, run):
    """Require pre-existing cargo runs. The full release command does not run them."""
    from verify_031 import rust_checks

    folder = local(root, run)
    for name in ("test.log", "release.log", "ablation.log"):
        need(local(folder, name).is_file(), "missing release input " + name)
    checks, files = rust_checks(folder, root / "tests", version=version(root))
    need(checks["test"]["passed"] > 0, "empty Rust results")
    # verify_032.gate also seals this independently run, filtered test.
    data = (folder / "ablation.log").read_bytes()
    need(data.count(b"test result:") == 1 and b"test result: ok. 1 passed; 0 failed;" in data
         and b"FAILED" not in data, "missing or failed ablation")
    return dict(checks=checks, test=files["test"], release=files["release"],
                ablation=hashlib.sha256(data).hexdigest())


def verified(root, run, exe, *, archive=True):
    v = version(root)
    source = local(root, run) / "results"
    target = local(root, "output/v" + v)
    engine = sha(local(root, exe))
    if archive:
        for name in ("validation.json", "release_schedule.json", "current_public.json"):
            need(sha(local(source, name)) == sha(local(target, name)), "different archived " + name)
    proof = json.loads((source / "validation.json").read_bytes())
    batch = json.loads((source / "release_schedule.json").read_bytes())
    need(batch["version"] == proof.get("version", v) == v
         and engine == proof["engine"] == batch["engine"], "wrong release batch")
    schedule(root, batch)
    need(proof["cases"]["failures"] == [] and proof["checks"]["test"] == proof["checks"]["release"] and all(
        type(proof["checks"][k]["passed"]) is int and proof["checks"][k]["passed"] > 0
        and proof["checks"][k].get("failed", 0) == 0
        for k in ("test", "release")), "incomplete test results")
    logs = rust_logs(root, run)
    need(logs["checks"] == proof["checks"] and logs["ablation"] == proof["files"]["ablation.log"],
         "unbound Rust test or ablation evidence")
    dev = proof["development_acceptance"]
    need(dev["schema"] == "PCBDevelopmentAcceptance/1" and dev["projects"]
         and json.loads((source / "current_public.json").read_bytes())["engine"] == engine
         and sha(source / "current_public.json") == dev["current_public_sha256"]
         == proof["files"]["results/current_public.json"], "missing stage review")
    for name, digest in proof["files"].items():
        need(sha(local(source.parent, name)) == digest, "changed validation evidence " + name)
    return dict(version=v, engine=engine, validation=sha(source / "validation.json"),
                schedule=sha(source / "release_schedule.json"), stages=dev["passed"])


def command(*args, data=None, env=None):
    child = dict(os.environ, PYTHONUTF8="1", GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0",
                 GH_PROMPT_DISABLED="1", **(env or {}))
    return subprocess.run(args, input=data, cwd=ROOT, env=child,
                          check=True, stdout=subprocess.PIPE).stdout


def save(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2).encode() + b"\n"
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        completed = Path(tmp) / "receipt.json"
        completed.write_bytes(data)
        try:
            # Windows rename, unlike POSIX rename, refuses an existing target.
            (os.rename if os.name == "nt" else os.link)(completed, path)
        except FileExistsError:
            need(path.read_bytes() == data, "refusing to replace a different receipt")
    return dict(file=str(path), sha256=sha(path))


def names(data):
    return set(filter(None, data.decode().split("\0")))


def notes(root, name):
    p = local(root, name)
    need(p.suffix.lower() in (".md", ".txt") and p.stat().st_size <= 20000,
         "expected a short UTF-8 release note")
    raw = p.read_bytes()
    text = raw.decode("utf-8-sig").replace("\r\n", "\n").strip()
    need(text and "\0" not in text and "\r" not in text, "invalid release note")
    return {"file": name, "sha256": hashlib.sha256(raw).hexdigest()}, text


def changes(root, files, v):
    need(files and len(files) == len(set(files)) == len({x.casefold() for x in files}), "duplicate files")
    result = {}
    for name in files:
        p = local(root, name)
        need((name.startswith(("src/", "tests/", "library/", "examples/", "experiments/",
                               "docs/", "knowledge/", "supply/", f"output/v{v}/"))
              or name in {"Cargo.toml", "Cargo.lock", "README.md", "AI-EDA.md", "CHANGELOG.md", "AGENTS.md"})
             and not any(x.startswith(".") or x in ("__pycache__", "target", "build")
                         for x in p.relative_to(root).parts)
             and not re.search(r"(?i)(credentials?|secrets?|(^|/)\.env|id_rsa|\.(exe|zip|pem|key|pfx|p12|pdb|pyc)$)", name),
             "not a distribution source " + name)
        result[name] = sha(p) if p.exists() else None
    return result


def digest(v):
    return hashlib.sha256(json.dumps(v, sort_keys=True, allow_nan=False).encode()).hexdigest()


def runtime(env):
    """Only hashes of the declared engineering environment enter the receipt."""
    keys = {"PATH", "PYTHONPATH", "PYTHONHOME", "AIEDA_RELEASE_RUN", "AIEDA_SPLIT_RELEASE", "AIEDA_RELEASE_CPUS",
            "AIEDA_TOTAL_WORKERS", "AIEDA_MATRIX_WORKERS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
            "OMP_NUM_THREADS", "CHECK29", "CHECK31", "COPPER31_OUT", "ENDPOINTS30_OUT", "AIEDA_LIBRARY"}
    keys.update(k for k in env if k.startswith("AIEDA_") or k.endswith("_OUT"))
    history = {k: sha(Path(v)) for k, v in env.items()
               if re.fullmatch(r"AIEDA(?:22|_PREVIOUS|_[0-9]{3})", k)}
    dependencies = sorted((p.name, p.version, digest(p.read_text("RECORD")))
                          for p in metadata.distributions() if p.name)
    return dict(runner=sha(Path(__file__)), dependencies=digest([dependencies, history]),
                environment=digest([sys.version, sha(Path(sys.executable)), platform.platform(),
                                    {k: env.get(k) for k in keys}]))


class Delivery:
    def __init__(self, root=ROOT, call=command, env=None):
        self.root, self.call = root, call
        self.env = env if env is not None else os.environ
        v = version(root)
        self.tag = "v" + v
        self.ref = "refs/tags/" + self.tag
        suffix = self.env.get("AIEDA_RELEASE_RUN", "")
        need(re.fullmatch(r"[A-Za-z0-9]{1,12}", suffix), "set an isolated AIEDA_RELEASE_RUN")
        self.suffix = suffix
        self.run = "build/s" + v.split(".")[1] + suffix
        work = local(root, self.run)
        self.start, self.gate, self.memo, self.seal = (local(work, f"{k}.json") for k in (
            "gate-started", "gate-passed", "package-passed", "release-locked"))
        self.zip = local(root, f"dist/AI-EDA-{self.tag}-windows-x64.zip")
        exe = self.env.get("AIEDA_EXE", "target/release/aieda.exe")
        self.exe = (root / exe).resolve().relative_to(root).as_posix()

    def git(self, *args):
        return self.call("git", *args).decode().strip()

    def head(self):
        gitdir = Path(self.git("rev-parse", "--absolute-git-dir"))
        need(gitdir.is_dir() and Path(self.git("rev-parse", "--show-toplevel")) == self.root
             and self.git("symbolic-ref", "HEAD") == MAIN and not self.call("git", "ls-files", "-u", "-z")
             and not any((gitdir / key).exists() for key in (
                 "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-apply", "rebase-merge",
                 "sequencer", "index.lock")), "wrong checkout or incomplete Git operation")
        head = self.git("rev-parse", "HEAD")
        need(re.fullmatch("[0-9a-f]{40}", head), "unknown HEAD")
        return head

    def status(self):
        # Reading an existing receipt does not re-run or attest any checks.
        return dict(tag=self.tag, head=self.head(), network="unchecked", receipts={
            p.name: sha(p) if p.exists() else None for p in (self.start, self.gate, self.memo, self.seal, self.zip)})

    def inputs(self):
        files = names(self.call("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                                "--", "Cargo.toml", "Cargo.lock", "src", "experiments", "tests", "library",
                                "examples", "knowledge", "supply", "docs/acceptance-v1.md",
                                "docs/acceptance-stages-060.md"))
        need({"src/main.rs", "Cargo.toml", "Cargo.lock", "experiments/portable.py",
              "experiments/release_058.py"} <= files, "missing release inputs")
        return dict(rust=rust_logs(self.root, self.run),
                    sources=digest({k: sha(local(self.root, k)) for k in files}),
                    run=self.run, exe=self.exe, engine=sha(local(self.root, self.exe)), **runtime(self.env))

    def verify(self):
        need(self.suffix, "set an isolated AIEDA_RELEASE_RUN")
        need(not any(p.exists() for p in (self.start, self.gate, self.memo, self.seal, self.gate.parent/"results")),
             "use a new verification directory")
        base, before = self.head(), self.inputs()
        need(not self.git("tag", "--list", self.tag), "existing tag")
        need(self.call(str(self.root / self.exe), "-V").decode().strip() == "aieda " + self.tag[1:],
             "engine version mismatch")
        start = save(self.start, dict(base=base, before=before))
        log = self.call(sys.executable, "-B", "experiments/release_058.py", "--current", "all",
                        env={"AIEDA_EXE": str(self.root / self.exe)})
        proof = verified(self.root, self.run, self.exe, archive=False)
        after = self.inputs()
        need(after == before and self.head() == base and proof["engine"] == before["engine"],
             "inputs changed during checks")
        need(sha(self.start) == start["sha256"], "verification start changed")
        return save(self.gate, dict(start=start["sha256"], after=after, report=proof,
                                    stdout_sha256=hashlib.sha256(log).hexdigest()))

    def reviewed(self, tree, base):
        need(re.fullmatch("[0-9a-f]{40}", tree or "") and self.git("write-tree") == tree,
             "review the exact index tree first")
        self.git("diff", "--quiet", "--")
        marks = self.call("git", "ls-files", "-v", "-z").split(b"\0")
        need(all(not row or row.startswith(b"H ") for row in marks), "unverified index flags")
        need(not self.call("git", "ls-files", "--others", "--exclude-standard", "-z"),
             "untracked release files")
        self.git("diff", "--cached", "--check", base, "--")
        changed = names(self.call("git", "diff", "--cached", "--no-renames", "--name-only", "-z", base, "--"))
        return digest(changes(self.root, sorted(changed), self.tag[1:]))

    def identity(self, tree):
        need(self.suffix, "set an isolated AIEDA_RELEASE_RUN")
        receipt = json.loads(self.gate.read_bytes())
        start = json.loads(self.start.read_bytes())
        need(receipt["start"] == sha(self.start)
             and re.fullmatch("[0-9a-f]{64}", receipt.get("stdout_sha256", "")),
             "wrong verification start or incomplete output")
        base = start["base"]
        need(re.fullmatch("[0-9a-f]{40}", base), "missing reviewed parent")
        inputs = self.inputs()
        need(start["before"] == receipt["after"] == inputs, "verified source or environment drift")
        need(verified(self.root, self.run, self.exe) == receipt["report"], "verification evidence drift")
        return dict(base=base, tree=tree, gate=digest(receipt), engine=inputs["engine"],
                    files=self.reviewed(tree, base))

    def checked_package(self, identity):
        item = json.loads(self.memo.read_bytes())
        need(item["identity"] == identity and item["zip"] == sha(self.zip)
             and re.fullmatch("[0-9a-f]{64}", item.get("stdout_sha256", "")), "package or tree mismatch")
        return item

    def package(self, tree, note=None):
        head = self.head()
        identity = self.identity(tree)
        need(head == identity["base"] and not self.git("tag", "--list", self.tag), "not at verified baseline")
        if not self.memo.exists():
            project = "project" + self.tag.split(".")[1]
            self.call(sys.executable, "-B", "experiments/acceptance_stages.py", f"output/{self.tag}/{project}")
            log = self.call(sys.executable, "-B", "experiments/portable.py",
                            env={"AIEDA_PACKAGE_EXE": str(self.root / self.exe)})
            lines = log.decode().splitlines()
            checksum = sha(self.zip)
            need(any(x.startswith("isolated runtime " + self.tag[1:] + " ") for x in lines)
                 and lines[-1].split()[:5] ==
                 [self.zip.name, checksum, str(self.zip.stat().st_size), "PE", identity["engine"]],
                 "portable smoke or digest missing")
            need(self.head() == head and self.identity(tree) == identity, "packaging drift")
            with ZipFile(self.zip) as z:
                need(z.testzip() is None and hashlib.sha256(z.read("dist/aieda.exe")).hexdigest()
                     == identity["engine"], "packaged PE mismatch")
            save(self.memo, dict(identity=identity, zip=checksum, stdout_sha256=hashlib.sha256(log).hexdigest()))
        packed = self.checked_package(identity)
        if note:
            return save(self.seal, dict(package=packed, notes=notes(self.root, note)[0]))
        return dict(file=str(self.memo), sha256=sha(self.memo), zip=packed["zip"])

    def inspect(self, lock):
        head = self.head()
        need(self.reviewed(lock["tree"], lock["base"]) == lock["files"], "release change set drift")
        if head != lock["base"]:
            need(self.git("log", "-1", "--format=%P%n%T%n%B") ==
                 f"{lock['base']}\n{lock['tree']}\n{self.message}", "diverged local HEAD")
        tagged = self.git("tag", "--list", self.tag)
        if tagged:
            need(head != lock["base"] and self.git("cat-file", "-t", self.ref) == "tag"
                 and self.git("rev-parse", self.ref + "^{}") == head
                 and self.git("for-each-ref", "--format=%(contents)", self.ref) == self.message,
                 "existing or incorrect tag")
        return dict(head=head, committed=head != lock["base"], annotated=bool(tagged))


    def api(self, suffix="", *extra):
        return json.loads(self.call("gh", "api", "--hostname", HOST, "repos/" + REPO + suffix, *extra))

    def remote(self, lock, state):
        for mode in ((), ("--push",)):
            need(self.git("remote", "get-url", *mode, "--all", "origin") in URLS, "unexpected origin")
        meta = self.api()
        need(meta["full_name"] == REPO and meta["private"] is True and meta["archived"] is False
             and meta["default_branch"] == "main" and meta["disabled"] is False
             and meta["permissions"]["push"] is True, "not a writable private repository")
        refs = self.git("ls-remote", "origin", MAIN, self.ref, self.ref + "^{}")
        actual = {ref: oid for oid, ref in (line.split() for line in refs.splitlines())}
        need(len(actual) == len(refs.splitlines()), "duplicate remote references")
        pushed = actual != {MAIN: lock["base"]}
        if pushed:
            need(state["annotated"] and actual == {
                MAIN: state["head"], self.ref: self.git("rev-parse", self.ref),
                self.ref + "^{}": state["head"]}, "diverged remote or conflicting tag")
        pages = self.api("/releases?per_page=100", "--paginate", "--slurp")
        need(isinstance(pages, list) and pages and all(isinstance(p, list) for p in pages),
             "ambiguous release listing")
        hits = [r for page in pages for r in page if r["tag_name"] == self.tag]
        if not hits:
            return pushed, None
        item = hits[0]
        need(pushed and len(hits) == 1 and item["name"] == self.title
             and item["body"].replace("\r\n", "\n").strip() == self.notes
             and item["prerelease"] is False and type(item["draft"]) is bool
             and type(item["id"]) is int and isinstance(item["assets"], list)
             and len(item["assets"]) <= 1 and (item["assets"] or item["draft"]),
             "unrelated or incomplete release")
        if item["assets"]:
            asset, = item["assets"]
            need(asset["name"] == self.zip.name and asset["state"] == "uploaded"
                 and asset["size"] == self.zip.stat().st_size and type(asset["id"]) is int,
                 "foreign or unfinished release asset")
        return pushed, item

    def download(self, lock, release):
        item, = release["assets"]
        payload = self.call("gh", "api", "--hostname", HOST,
                            f"repos/{REPO}/releases/assets/{item['id']}",
                            "-H", "Accept: application/octet-stream")
        need(hashlib.sha256(payload).hexdigest() == lock["zip"], "downloaded asset hash mismatch")

    def publish(self, tree, expected):
        raw = self.seal.read_bytes()
        need(hashlib.sha256(raw).hexdigest() == expected, "supply reviewed release lock SHA-256")
        release = json.loads(raw)
        identity = self.identity(tree)
        packed = self.checked_package(identity)
        need(release["package"] == packed, "different package receipt")
        key, self.description = notes(self.root, release["notes"]["file"])
        need(key == release["notes"], "release notes changed")
        lock = dict(identity, zip=packed["zip"])
        self.message = f"AI-EDA {self.tag} | {expected}"
        state = self.inspect(lock)
        self.title = "AI-EDA " + self.tag
        self.notes = (f"{self.title}\n\n{self.description}\n\n"
                      f"Windows x64 ZIP SHA-256 `{lock['zip']}`  \n"
                      f"PE SHA-256 `{lock['engine']}`\n\n"
                      f"<!-- {self.message} -->")
        pushed, item = self.remote(lock, state)
        if not state["committed"]:
            need(self.inspect(lock) == state, "precommit drift")
            self.git("commit", "-m", self.message)
            state = self.inspect(lock)
            need(state["committed"], "commit not confirmed")
        if not state["annotated"]:
            self.git("tag", "-a", self.tag, "-m", self.message, state["head"])
            state = self.inspect(lock)
            need(state["annotated"], "annotated tag not confirmed")
        if not pushed:
            pushed, item = self.remote(lock, state)
            if not pushed:
                need(self.inspect(lock) == state, "prepush drift")
                self.git("-c", "remote.origin.mirror=false", "push", "--atomic", "--no-follow-tags",
                         "--no-recurse-submodules",
                         "origin", f"{state['head']}:{MAIN}", f"{self.git('rev-parse', self.ref)}:{self.ref}")
                pushed, item = self.remote(lock, state)
        need(pushed, "atomic update not confirmed")
        gh = ("gh", "release")
        repo = ("--repo", HOST + "/" + REPO)
        if item is None:
            self.call(*gh, "create", self.tag, *repo, "--verify-tag", "--draft",
                      "--title", self.title, "--notes", self.notes)
            _, item = self.remote(lock, state)
        need(item, "unknown draft")
        if not item["assets"]:
            need(item["draft"] and sha(self.zip) == lock["zip"], "unstable asset")
            self.call(*gh, "upload", self.tag, str(self.zip), *repo)
            _, item = self.remote(lock, state)
        need(item and item["assets"], "missing asset")
        self.download(lock, item)
        if item["draft"]:
            pushed, confirmed = self.remote(lock, state)
            # A successful GET may itself increment download_count.
            need(pushed and confirmed and confirmed["id"] == item["id"] and confirmed["draft"]
                 and confirmed["assets"] and confirmed["assets"][0]["id"] == item["assets"][0]["id"],
                 "release changed during download")
            self.api(f"/releases/{item['id']}", "--method", "PATCH", "-F", "draft=false")
            _, live = self.remote(lock, state)
            need(live and live["id"] == item["id"] and not live["draft"]
                 and live["assets"][0]["id"] == item["assets"][0]["id"], "release not confirmed")
            self.download(lock, live)
        return dict(tag=self.tag, commit=state["head"], annotated=self.git("rev-parse", self.ref),
                    zip_sha256=lock["zip"], release_id=item["id"], downloaded=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", nargs="?", default="status",
                        choices=["status", "verify", "package", "publish"])
    parser.add_argument("--tree", help="explicit reviewed index tree for package or publish")
    parser.add_argument("--notes", type=Path, help="lock a reviewed UTF-8 note after packaging")
    parser.add_argument("--sha256", help="reviewed SHA-256 of release-locked.json for publish")
    args = parser.parse_args()
    need(__debug__ and os.name == "nt" and Path.cwd().resolve() == ROOT,
         "run from the project root on Windows with checks enabled")
    need(not any(k in os.environ for k in (
        "GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS")),
        "unexpected Git environment")
    flow = Delivery()
    if args.action in ("status", "verify"):
        need(not (args.tree or args.notes or args.sha256), "unexpected arguments")
        result = flow.status() if args.action == "status" else flow.verify()
    elif args.action == "package":
        need(args.tree and not args.sha256, "supply reviewed --tree")
        note = args.notes.absolute().relative_to(ROOT).as_posix() if args.notes else None
        result = flow.package(args.tree, note)
    else:
        need(args.tree and args.sha256 and not args.notes, "supply reviewed --tree and --sha256")
        result = flow.publish(args.tree, args.sha256)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

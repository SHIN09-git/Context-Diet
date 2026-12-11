"""Fetch an isolated, detached checkout. Never change an existing checkout."""
import datetime
import hashlib
import io
import json
import tarfile
from .common import BASE, PIN, command, git, install_deps, verify_base


def api(path):
    return command("gh", "api", f"repos/{PIN['repository']}/{path}")


def archive_fallback():
    """Reconstruct this unsigned, shallow Git object when smart HTTP is unavailable."""
    rev = PIN["commit"]
    meta = json.loads(api("git/commits/" + rev))
    if meta["sha"] != rev or meta["tree"]["sha"] != PIN["tree"]:
        raise ValueError("unexpected GitHub metadata")
    with tarfile.open(fileobj=io.BytesIO(api("tarball/" + rev)), mode="r:gz") as archive:
        for entry in archive:
            if entry.isdir():
                continue
            name = entry.name.split("/", 1)[1]
            dest = (BASE / name).resolve()
            if (not entry.isfile() or not dest.is_relative_to(BASE) or ".git" in dest.parts
                    or "\\" in name or ":" in name or dest.exists()):
                raise ValueError("unexpected archive member")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(archive.extractfile(entry).read())
            if entry.mode & 0o111:
                dest.chmod(0o755)
    git("add", "-f", "--", ".")
    bind_archive(meta)


def bind_archive(meta):
    tree = git("write-tree")
    if tree != PIN["tree"]:
        raise ValueError("archive does not reproduce pinned Git tree")
    lines = ["tree " + tree] + ["parent " + p["sha"] for p in meta["parents"]]
    for role in ("author", "committer"):
        person = meta[role]
        ts = int(datetime.datetime.fromisoformat(person["date"]).timestamp())
        lines.append(f"{role} {person['name']} <{person['email']}> {ts} +0800")
    raw = "\n".join(lines + ["", meta["message"].rstrip("\n"), ""]).encode()
    if hashlib.sha1(f"commit {len(raw)}\0".encode() + raw).hexdigest() != PIN["commit"]:
        raise ValueError("archive commit mismatch, use git fetch instead")
    git("hash-object", "-w", "-t", "commit", "--stdin", data=raw)
    (BASE / ".git/shallow").write_bytes((PIN["commit"] + "\n").encode())


def prepare():
    if not BASE.exists():
        BASE.mkdir(parents=True)
        git("init", "-b", "isolated")
        git("config", "core.autocrlf", "false")
        try:
            git("-c", "http.version=HTTP/1.1", "fetch", "--depth=1", "--no-tags",
                f"https://github.com/{PIN['repository']}.git", PIN["commit"])
        except RuntimeError:
            archive_fallback()
        git("checkout", "--detach", PIN["commit"])
    verify_base()
    install_deps()
    print("Verified", PIN["commit"], PIN["tree"])

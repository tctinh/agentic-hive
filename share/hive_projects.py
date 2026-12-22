"""Projects for Hive: create, list, switch a member's project, and read a project's dev logs.

A project is a name shared by four things Hive already has: a shared channel
(<project>), team channels (<project>/<team>), a dev-log folder
(artifacts/devlogs/<project>/) and a working folder (projects/<project>/). A
member's profile names the project it works on. This module adds the missing
registry (state/projects.json) and the commands to create and switch projects,
without moving or renaming anything an existing project, Debter included, owns.
"""
import argparse
import fcntl
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import hive_devlogs
import hive_members

HANDLE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
RESERVED = {"all", "beekeeper", "dm", "hive", "legacy"}


def check(name):
    name = (name or "").strip().lower()
    if not HANDLE.fullmatch(name) or name.endswith(".") or name in RESERVED or name.startswith("beekeeper-"):
        raise ValueError("project: use 1–64 lowercase letters, digits, dots, underscores or hyphens; "
                         "not hive, legacy, dm, all or a Beekeeper name")
    return name


def _path(root):
    return Path(root) / "state/projects.json"


def _load(root):
    try:
        data = json.loads(_path(root).read_text())
        return data["projects"] if isinstance(data.get("projects"), dict) else {}
    except (OSError, ValueError, KeyError, AttributeError):
        return {}


def _save(root, projects):
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".projects-")
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump({"projects": projects}, stream, indent=2, sort_keys=True)
        os.chmod(temporary, 0o664)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _lock(root):
    stream = (Path(root) / ".projects.lock").open("a")
    fcntl.flock(stream, fcntl.LOCK_EX)
    return stream


def _channels(root):
    try:
        return json.loads((Path(root) / "channels.json").read_text()).get("channels", {})
    except (OSError, ValueError):
        return {}


def _count_devlogs(root, name):
    return len(list((Path(root) / "artifacts/devlogs" / name).glob("*/index.md")))


def listing(root):
    """Every known project: registered, or implied by dev logs, channels or member profiles."""
    root = Path(root)
    registered = _load(root)
    names = set(registered)
    base = root / "artifacts/devlogs"
    if base.is_dir():
        names.update(p.name for p in base.iterdir() if p.is_dir() and HANDLE.fullmatch(p.name))
    for channel in _channels(root):
        head = channel.split("/")[0]
        if head not in RESERVED and HANDLE.fullmatch(head):
            names.add(head)
    members = hive_members.profiles(root)
    names.update(m["project"] for m in members if m.get("project"))
    rows = []
    for name in sorted(names - RESERVED):
        info = registered.get(name, {})
        workdir = info.get("workdir") or (str(root / "projects" / name) if (root / "projects" / name).is_dir() else None)
        rows.append({
            "name": name,
            "purpose": info.get("purpose") or (_channels(root).get(name, {}).get("purpose") or ""),
            "workdir": workdir,
            "folder": str(root / "projects" / name) if (root / "projects" / name).is_dir() else None,
            "devlogs": _count_devlogs(root, name),
            "members": sorted(m["member"] for m in members if m.get("project") == name),
            "related": [r for r in registered.get(name, {}).get("related", []) if r != name],
            "registered": name in registered,
        })
    return rows


def show(root, name):
    name = check(name)
    row = next((r for r in listing(root) if r["name"] == name), None)
    if row is None:
        raise ValueError(f"unknown project: {name} (hive project list)")
    return row


def create(root, name, purpose="", workdir=None, actor=None, related=()):
    import hive_messages
    root = Path(root)
    name = check(name)
    actor = actor or os.environ.get("HIVE_MEMBER") or "beekeeper"
    with _lock(root):
        projects = _load(root)
        if name in projects:
            raise ValueError(f"project already exists: {name}")
        # A project that already has dev logs, channels or members but was never
        # registered (Debter, for one) is adopted: registered in place, nothing moved.
        adopting = any(r["name"] == name for r in listing(root))
        # The workspace folder (notes, gathered artifacts) is always projects/<name>;
        # the working folder for code may be elsewhere, such as a shared repository.
        folder = root / "projects" / name
        code = Path(workdir).resolve() if workdir else folder
        if workdir and not code.is_dir():
            raise ValueError("working folder must be an existing directory")
        folder.mkdir(parents=True, exist_ok=True)
        (root / "artifacts/devlogs" / name).mkdir(parents=True, exist_ok=True)
        note = folder / "PROJECT.md"
        if not note.exists():
            note.write_text(f"# {name}\n\n{purpose or 'Purpose not written yet.'}\n\n"
                            + (f"Code: {code}\n" if code != folder else "")
                            + f"Dev logs: $HIVE_ROOT/artifacts/devlogs/{name}/<article>/index.md\n"
                            f"Channel: {name}. Keep current direction in this folder, not in chat.\n")
        if name not in _channels(root):
            hive_messages.channel_edit(root, actor, "create", name, purpose=purpose or f"{name} project")
        related = [check(r) for r in related]
        projects[name] = {"purpose": purpose, "workdir": str(code), "related": related,
                          "created": datetime.now(timezone.utc).isoformat(timespec="seconds"), "by": actor,
                          **({"adopted": True} if adopting else {})}
        _save(root, projects)
    return show(root, name)


def relate(root, name, other, remove=False):
    """Mark another project as related: its dev logs then appear in this project's brief.
    Nothing links projects by default; the Beekeeper decides."""
    root = Path(root)
    name, other = check(name), check(other)
    show(root, name), show(root, other)
    with _lock(root):
        projects = _load(root)
        info = projects.setdefault(name, {"purpose": "", "workdir": None, "related": []})
        links = [r for r in info.get("related", []) if r != other]
        info["related"] = links if remove else links + [other]
        _save(root, projects)
    return show(root, name)


def switch(root, member, name, use_workdir=False):
    """Point a member at a project: profile, project channel and (optionally) working folder.

    The member follows the new project's channel and stops following the
    channels of the project it leaves (hive_messages.sync_profile)."""
    import hive_messages
    root = Path(root)
    name = check(name)
    row = show(root, name)
    member = hive_members.resolve(root, member)
    workdir = row["workdir"] if use_workdir and row["workdir"] else None
    profile = hive_members.update(root, member, project=name, workdir=workdir)
    channels = _channels(root)
    if name not in channels:
        hive_messages.channel_edit(root, member, "create", name, purpose=row["purpose"] or f"{name} project")
    hive_messages.channel_edit(root, member, "subscribe", name, member=member)
    return {"member": member, "project": name, "team": profile.get("team"), "workdir": profile.get("workdir"),
            "channel": name, "devlogs": row["devlogs"]}


def devlogs(root, project=None, limit=10):
    result = hive_devlogs.articles(root)["articles"]
    if project:
        project = check(project)
        result = [a for a in result if a["project"] == project]
    return result[:limit]


def brief(root, member, limit=6):
    """A few lines for a model that must know where its project's dev logs are."""
    root = Path(root)
    profile = next((p for p in hive_members.profiles(root) if p["member"] == member), {})
    project = profile.get("project")
    lines = []
    if project:
        row = next((r for r in listing(root) if r["name"] == project), None)
        lines.append(f"Your project: {project}" + (f" ({row['purpose']})" if row and row["purpose"] else "") + ".")
        if row and row["workdir"]:
            lines.append(f"Project folder: {row['workdir']}")
        found = devlogs(root, project, limit)
        lines.append(f"Dev logs ({_count_devlogs(root, project)}) in {root}/artifacts/devlogs/{project}/<article>/index.md"
                     + (", newest first:" if found else ": none yet."))
        for a in found:
            lines.append(f"- {a['id'].split('/')[1]} ({a['date'][:10]}): {a['title']}")
    else:
        lines.append("No project is set for you. `hive project list` shows projects; `hive project switch <name>` picks one.")
    related = (row or {}).get("related", []) if project else []
    for other in related:
        found = devlogs(root, other, 3)
        if found:
            lines.append(f"Related project {other} (linked by the Beekeeper), latest dev logs in {root}/artifacts/devlogs/{other}/:")
            lines += [f"- {a['id'].split('/')[1]} ({a['date'][:10]}): {a['title']}" for a in found]
    lines.append("Read an article by its path. Look at other projects only when the Beekeeper sends you there.")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(prog="hive project", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list").add_argument("--json", action="store_true")
    p = sub.add_parser("show"); p.add_argument("name"); p.add_argument("--json", action="store_true")
    p = sub.add_parser("create"); p.add_argument("name"); p.add_argument("--purpose", default="")
    p.add_argument("--dir", dest="workdir")
    p.add_argument("--related", action="append", default=[], help="a project whose dev logs this one may use")
    p = sub.add_parser("link"); p.add_argument("name"); p.add_argument("other"); p.add_argument("--remove", action="store_true")
    p = sub.add_parser("switch"); p.add_argument("name"); p.add_argument("member", nargs="?")
    p.add_argument("--use-dir", action="store_true", help="also set the member's working folder to the project's")
    p = sub.add_parser("devlogs"); p.add_argument("project", nargs="?"); p.add_argument("--limit", type=int, default=10)
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("brief"); p.add_argument("member", nargs="?"); p.add_argument("--limit", type=int, default=6)
    args = parser.parse_args()
    root = Path(os.environ.get("HIVE_ROOT", "/srv/hive"))
    member = getattr(args, "member", None) or os.environ.get("HIVE_MEMBER")
    try:
        if args.command == "list":
            rows = listing(root)
            if args.json:
                print(json.dumps(rows))
            for r in ([] if args.json else rows):
                print(f"{r['name']}\t{r['devlogs']} dev logs\t{len(r['members'])} members\t{r['purpose']}")
        elif args.command == "show":
            row = show(root, args.name)
            print(json.dumps(row) if args.json else "\n".join(f"{k}: {v}" for k, v in row.items()))
        elif args.command == "create":
            row = create(root, args.name, args.purpose, args.workdir, related=args.related)
            print(f"created project {row['name']}: workspace folder {row['folder']}, working folder {row['workdir']}, channel {row['name']}, "
                  f"dev logs artifacts/devlogs/{row['name']}/. Next: hive project switch {row['name']} <member>")
        elif args.command == "link":
            row = relate(root, args.name, args.other, args.remove)
            print(f"{row['name']} related projects: {', '.join(row['related']) or 'none'}")
        elif args.command == "switch":
            if not member:
                raise ValueError("name the member, or run as a member (HIVE_MEMBER)")
            r = switch(root, member, args.name, args.use_dir)
            print(f"{r['member']} now works on project {r['project']} (channel {r['channel']}, {r['devlogs']} dev logs). "
                  "A running session sees it at its next prompt.")
        elif args.command == "devlogs":
            rows = devlogs(root, args.project, args.limit)
            if args.json:
                print(json.dumps(rows))
            for a in ([] if args.json else rows):
                print(f"{a['id']}\t{a['date'][:10]}\t{a['title']}\t{root}/{a['source']}")
        elif args.command == "brief":
            print(brief(root, member or "", args.limit))
    except (ValueError, OSError, StopIteration) as error:
        parser.exit(1, f"hive project: {error}\n")


if __name__ == "__main__":
    main()

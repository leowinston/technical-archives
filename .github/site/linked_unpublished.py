"""Which unpublished notes and files do published pages already link to?

The site build unlinks every link from a published note to something that
isn't published (prepare.py's drop_dead_links). This lists those targets,
ranked by how many links point at each, so a sort of the review queue can
start with what readers already try to open.

    python .github/site/prepare.py --queue          # tracked files, as the site
    python .github/site/prepare.py --queue --all    # everything on disk: only truly missing targets

It prints a summary and writes `.workspace/Linked but unpublished.md`
(local only: `.workspace/` is git-ignored). For a note that sits on disk in
a review-queue folder it prints the `git add -f` line that publishes it,
and adds nothing itself.
"""
import subprocess
from collections import defaultdict
from datetime import date
from pathlib import Path

NOTE_SUFFIX = ".md"
QUEUE_HEADING = "# Review queue"
REPORT_NAME = "Linked but unpublished.md"


def review_queue_lines(root):
    """Line numbers of .gitignore's "Review queue" block: from its comment
    to the next blank line."""
    lines = (root / ".gitignore").read_text(encoding="utf-8").split("\n")
    block, inside = set(), False
    for number, line in enumerate(lines, start=1):
        if line.startswith(QUEUE_HEADING):
            inside = True
        elif inside and not line.strip():
            inside = False
        if inside:
            block.add(number)
    return block


def ignored_by(root, paths):
    """{path: .gitignore line number} for the paths a .gitignore pattern ignores."""
    if not paths:
        return {}
    try:
        out = subprocess.run(["git", "check-ignore", "-v", "-z", "--stdin"], cwd=root, capture_output=True,
                             input="\0".join(paths).encode("utf-8")).stdout.decode("utf-8")
    except OSError:
        return {}
    fields = out.split("\0")
    found = {}
    # -z -v gives source, line, pattern, path for each ignored path
    for i in range(0, len(fields) - 3, 4):
        source, line, pattern, path = fields[i:i + 4]
        if source.endswith(".gitignore") and line.isdigit() and not pattern.startswith("!"):
            found[path] = int(line)
    return found


def tracked_by_git(root, paths):
    """The paths git tracks: files in the repo that the site leaves out on
    purpose (AGENTS.md, tools/, .github/)."""
    if not paths:
        return set()
    try:
        out = subprocess.run(["git", "ls-files", "-z", "--", *paths], cwd=root, capture_output=True).stdout
    except OSError:
        return set()
    return {p for p in out.decode("utf-8").split("\0") if p}


def collect(root, files, published, drop_dead_links):
    """{target: [published page, ...]} for every link the build removes,
    one entry per link, and the number of links removed."""
    targets = defaultdict(list)
    removed = 0
    for rel in files:
        if rel.suffix != NOTE_SUFFIX:
            continue
        dead = []
        _, n = drop_dead_links((root / rel).read_text(encoding="utf-8"), rel, published, dead=dead)
        removed += n
        for target in dead:
            targets[target].append(rel.as_posix())
    return targets, removed


def rank(root, targets):
    """Rows, most-linked first: target, links, the pages linking to it,
    whether it's a note, and its status on this machine."""
    queue = review_queue_lines(root)
    on_disk = [t for t in targets if (root / t).is_file()]
    ignored = ignored_by(root, on_disk)
    in_git = tracked_by_git(root, on_disk)
    rows = []
    for target, pages in targets.items():
        if target in in_git:
            status = "left out"         # tracked, but the build never publishes it
        elif target not in on_disk:
            status = "missing"          # no file at that path: a typo or a rename
        elif ignored.get(target) in queue:
            status = "review queue"     # waiting for approval
        elif target in ignored:
            status = "kept local"       # ignored on purpose (sources, photos)
        else:
            status = "untracked"        # on disk, not ignored, never added
        rows.append({"target": target, "links": len(pages), "pages": sorted(set(pages)),
                     "note": target.endswith(NOTE_SUFFIX), "status": status})
    rows.sort(key=lambda r: (-r["links"], r["target"].lower()))
    return rows


STATUS_WORDS = {
    "review queue": "in the review queue",
    "kept local": "kept local on purpose by .gitignore",
    "untracked": "on disk, not added",
    "left out": "in the repo, but the site leaves it out",
    "missing": "not on this machine",
}


def approve_line(row):
    return f'git add -f "{row["target"]}"' if row["note"] and row["status"] == "review queue" else ""


def markdown(rows, removed, everything, today):
    notes = [r for r in rows if r["note"]]
    files = [r for r in rows if not r["note"]]
    links = sum(r["links"] for r in rows)
    scope = "everything on disk (--all)" if everything else "the notes git tracks, as the site does"
    out = ["# Linked but unpublished", "",
           f"Written by `python .github/site/prepare.py --queue` on {today}, from {scope}.",
           f"{links} links on published pages point at {len(rows)} things that aren't published "
           f"({len(notes)} notes, {len(files)} other files). The build removed {removed} links.", "",
           "Most-linked first. To publish an approved note, follow AGENTS.md: the `git add -f` line below is "
           "step 2, and the note also needs any new files in `Assets/`, its line in `Index.md`, and to come "
           "off `Review Queue.md`.", ""]
    for title, group in (("Notes", notes), ("Other files", files)):
        out += [f"## {title} ({len(group)})", ""]
        if not group:
            out += ["None.", ""]
        for r in group:
            out.append(f"- **{r['links']}** `{r['target']}`: {STATUS_WORDS[r['status']]}")
            shown = r["pages"][:5]
            more = len(r["pages"]) - len(shown)
            out.append("    - linked from " + ", ".join(f"`{p}`" for p in shown) + (f" and {more} more" if more else ""))
            if approve_line(r):
                out.append(f"    - approve: `{approve_line(r)}`")
        out.append("")
    return "\n".join(out)


def summary(rows, removed, report_path, top=10):
    notes = [r for r in rows if r["note"]]
    links = sum(r["links"] for r in rows)
    lines = [f"linked but unpublished: {links} links to {len(rows)} targets ({len(notes)} notes); "
             f"the build removed {removed} links"]
    for r in notes[:top]:
        lines.append(f"  {r['links']:>3}  {r['target']}  [{r['status']}]")
        if approve_line(r):
            lines.append(f"       {approve_line(r)}")
    if len(notes) > top:
        lines.append(f"  ... {len(notes) - top} more notes")
    lines.append(f"full list: {report_path}")
    return "\n".join(lines)


def report(root, files, published, drop_dead_links, everything=False, today=None):
    """Builds the list, writes the report, and returns the summary to print."""
    targets, removed = collect(root, files, published, drop_dead_links)
    rows = rank(root, targets)
    path = root / ".workspace" / REPORT_NAME
    path.parent.mkdir(exist_ok=True)
    path.write_text(markdown(rows, removed, everything, today or date.today().isoformat()), encoding="utf-8")
    return summary(rows, removed, Path(".workspace") / REPORT_NAME)

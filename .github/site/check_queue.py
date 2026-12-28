"""Checks `prepare.py --queue` on a throwaway copy of the vault.

    python .github/site/check_queue.py

It copies what git tracks or would track (and .gitignore) into a temporary folder, plants a
held note in a review-queue folder, a held source file and a stray note
where published pages link, then checks that:
  - the build's output in _docs/ is byte-identical with and without --queue
  - the links listed add up to the links the build removes
  - each planted target gets the right status, and only the held note gets
    an approve line
Nothing in the real vault is touched.
"""
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROW = re.compile(r"^- \*\*(\d+)\*\* `(.+)`: (.+)$")


def listed(root, *flags):
    out = subprocess.run(["git", "ls-files", "-z", *flags], cwd=root, capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def digest(folder):
    h = hashlib.sha256()
    for p in sorted(folder.rglob("*")):
        if p.is_file():
            h.update(p.relative_to(folder).as_posix().encode("utf-8"))
            h.update(p.read_bytes())
    return h.hexdigest()


def run(copy, *flags):
    return subprocess.run([sys.executable, ".github/site/prepare.py", *flags], cwd=copy,
                          capture_output=True, text=True, check=True).stdout


def rows(copy):
    text = (copy / ".workspace" / "Linked but unpublished.md").read_text(encoding="utf-8")
    found, last = {}, None
    for line in text.split("\n"):
        m = ROW.match(line)
        if m:
            last = m.group(2)
            found[last] = {"links": int(m.group(1)), "status": m.group(3), "approve": None}
        elif last and line.strip().startswith("- approve:"):
            found[last]["approve"] = line.split("`")[1]
    return found


def main():
    failures = []

    def check(ok, what):
        print(("ok   " if ok else "FAIL ") + what)
        if not ok:
            failures.append(what)

    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "vault"
        tracked = listed(ROOT, "--cached")                      # approved notes may be force-added
        new = listed(ROOT, "--others", "--exclude-standard")    # new files not yet committed, like this one
        for rel in tracked + new:
            dest = copy / rel
            if (ROOT / rel).is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / rel, dest)
        subprocess.run(["git", "init", "-q"], cwd=copy, check=True)
        subprocess.run(["git", "add", "-f", "--pathspec-from-file=-", "--pathspec-file-nul"], cwd=copy, check=True,
                       input="\0".join(r for r in tracked + new if (copy / r).is_file()).encode("utf-8"))

        plain = run(copy)
        before = digest(copy / "_docs")
        removed = int(re.search(r"(\d+) links to unpublished notes removed", plain).group(1))
        out = run(copy, "--queue")
        check(digest(copy / "_docs") == before, "_docs/ is byte-identical with and without --queue")
        found = rows(copy)
        check(sum(r["links"] for r in found.values()) == removed,
              f"the listed links add up to the {removed} the build removes")
        check(f"the build removed {removed} links" in out, "the printed summary gives both totals")

        notes = [t for t, r in found.items() if t.endswith(".md")]
        queue_note = next((t for t in notes if "/Explorations " in t or "/Topics " in t), None)
        source = next((t for t in found if t.endswith(".pdf")), None)
        planted = {}
        if queue_note:
            planted[queue_note] = "in the review queue"
        if source:
            planted[source] = "kept local on purpose by .gitignore"
        for target in planted:
            (copy / target).parent.mkdir(parents=True, exist_ok=True)
            (copy / target).write_text("held\n", encoding="utf-8")
        run(copy, "--queue")
        found = rows(copy)
        check(bool(queue_note), "a linked note in a review-queue folder exists to plant")
        for target, status in planted.items():
            check(found.get(target, {}).get("status") == status, f"{target}: {status}")
        if queue_note:
            check(found[queue_note]["approve"] == f'git add -f "{queue_note}"', "the held note gets its git add -f line")
        others = [t for t, r in found.items() if r["approve"] and t != queue_note]
        check(not others, "nothing else gets an approve line")
        check(digest(copy / "_docs") == before, "planting files on disk doesn't change the tracked build")

        run(copy, "--queue", "--all")
        everything = rows(copy)
        check(not any(t in everything for t in planted),
              "with --all, the planted files count as published and drop off the list")
        left = [t for t, r in everything.items()
                if r["status"] not in ("not on this machine", "in the repo, but the site leaves it out")]
        check(not left, "with --all, only targets missing from disk are left" + (f" (also: {left[:3]})" if left else ""))

        # A note left unstaged outside the review queue, which a published page links to.
        (copy / "self-study" / "check-page.md").write_text("# Check\n\nSee [the stray](check-stray.md).\n", encoding="utf-8")
        (copy / "self-study" / "check-stray.md").write_text("held\n", encoding="utf-8")
        subprocess.run(["git", "add", "self-study/check-page.md"], cwd=copy, check=True)
        run(copy, "--queue")
        stray = rows(copy).get("self-study/check-stray.md", {})
        check(stray.get("status") == "on disk, not added" and not stray.get("approve"),
              "a note left unstaged outside the review queue is listed as on disk, not added, with no approve line")

    print(f"{len(failures)} failed" if failures else "all passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()

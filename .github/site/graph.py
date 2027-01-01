"""Build the Map page: every published note as a dot, every link between two
notes as a line.

Runs after prepare.py, on the staged copy in _docs/, so the map shows exactly
what the site publishes (links to unpublished notes are already gone). No note
in the vault is read or changed. It writes:

  _docs/map.md                 the page (title "Map", top of the site's nav)
  _docs/javascripts/graph.json nodes and links
  _docs/javascripts/map.js     the drawing, copied from .github/site/map.js
  _docs/stylesheets/map.css    its look, copied from .github/site/map.css

    python .github/site/prepare.py && python .github/site/graph.py
"""
import json
import re
import shutil
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
SITE = Path(__file__).resolve().parent
OUT = ROOT / "_docs"

FENCE = re.compile(r"^\s*(?:>\s*)*(```|~~~)")
LINK = re.compile(r"(!?)\[((?:[^\[\]]|\[[^\]]*\])*)\]\(((?:[^()\s]|\([^()\s]*\))+)\)")
WIKILINK = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
CODE_SPAN = re.compile(r"`[^`\n]*`")
H1 = re.compile(r"^#\s+(.+?)\s*#*\s*$")
LISTING = ("index.md", "README.md")

PAGE = """---
title: Map
hide:
  - toc
---
# Map

Every published note is a dot, and every link between two notes is a line. Notes that link to each other a lot \
pull together, so a topic sits among the explorations built on it. Point at a dot (or tap it) to see its name; \
click it (or tap it again) to open the note. Drag to move the map, and zoom with + and −. On a phone, one \
finger still scrolls the page; two fingers move and zoom the map.

<div class="ta-map" id="ta-map" data-graph="../javascripts/graph.json" markdown="0">
  <div class="ta-map__bar">
    <input class="ta-map__search" type="search" placeholder="Find a note" aria-label="Find a note">
    <label class="ta-map__toggle"><input type="checkbox" class="ta-map__indexes"> Index pages</label>
    <span class="ta-map__zoom">
      <button type="button" class="ta-map__zoom-in" aria-label="Zoom in">+</button>
      <button type="button" class="ta-map__zoom-out" aria-label="Zoom out">−</button>
      <button type="button" class="ta-map__fit" aria-label="Show the whole map">Fit</button>
    </span>
    <span class="ta-map__count" role="status"></span>
  </div>
  <div class="ta-map__stage">
    <canvas class="ta-map__canvas" aria-label="Map of the notes and the links between them"></canvas>
    <div class="ta-map__hint" aria-hidden="true"></div>
  </div>
  <div class="ta-map__legend"></div>
  <noscript>The map needs JavaScript. Every note is also in the menu.</noscript>
</div>
<link rel="stylesheet" href="../stylesheets/map.css">
<script src="../javascripts/map.js"></script>
"""


def split_frontmatter(text):
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            return text[4:end], text[end + 4:]
    return "", text


def title_of(text, path):
    for line in split_frontmatter(text)[1].split("\n"):
        m = H1.match(line)
        if m:
            return re.sub(r"\$([^$]*)\$", r"\1", m.group(1)).replace("\\", "").strip()
    return path.stem


def url_of(path):
    """Where MkDocs serves a page (use_directory_urls): a/b/Note.md -> a/b/Note/."""
    if path.name in LISTING:
        folder = path.parent.as_posix()
        return "" if folder == "." else folder + "/"
    return path.with_suffix("").as_posix() + "/"


def resolve(page, target, pages):
    parts = []
    for part in (page.parent / target).parts:
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part != ".":
            parts.append(part)
    path = "/".join(parts)
    return path if path in pages else None


def links_from(page, text, pages, by_name):
    """Notes this page links to: Markdown links in the body (not in code), and
    [[wikilinks]] in the frontmatter, such as an exploration's topics:."""
    front, body = split_frontmatter(text)
    found, in_fence = set(), False
    for line in body.split("\n"):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for bang, _label, target in LINK.findall(CODE_SPAN.sub("", line)):
            if bang or re.match(r"[a-z][a-z0-9+.-]*:", target, re.I):
                continue
            path = unquote(target.split("#")[0])
            if path.endswith(".md"):
                hit = resolve(page, path, pages)
                if hit:
                    found.add(hit)
    for name in WIKILINK.findall(front):
        name = name.strip() + ("" if name.strip().endswith(".md") else ".md")
        if "/" in name:
            hit = resolve(page, name, pages)
        else:
            same = by_name.get(name, [])
            local = [p for p in same if Path(p).parent == page.parent]
            pick = local or same
            hit = pick[0] if len(pick) == 1 else None
        if hit:
            found.add(hit)
    found.discard(page.as_posix())
    return found


def build(docs=OUT):
    pages = {p.relative_to(docs).as_posix(): p.read_text(encoding="utf-8")
             for p in sorted(docs.rglob("*.md")) if p.relative_to(docs).as_posix() != "map.md"}
    by_name = {}
    for path in pages:
        by_name.setdefault(Path(path).name, []).append(path)

    # A section is a folder with its own index page; a note belongs to the nearest one.
    sections = {}
    for path, text in pages.items():
        if Path(path).name == "index.md":
            name = re.sub(r"\s*[—–-]?\s*Index$", "", title_of(text, Path(path))).strip()
            sections[Path(path).parent.as_posix()] = name
    order = sorted(sections, key=lambda folder: (folder.split("/")[0] != "academic",
                                                 folder.split("/")[0] != "self-study", folder))

    def section_of(path):
        for folder in Path(path).parents:
            if folder.as_posix() in sections:
                return order.index(folder.as_posix())
        return None

    ids = {path: i for i, path in enumerate(pages)}
    nodes = []
    for path, text in pages.items():
        p = Path(path)
        nodes.append({"title": "Technical Archives" if path == "README.md" else title_of(text, p),
                      "url": url_of(p), "group": section_of(path),
                      "index": p.name in LISTING})
    edges = set()
    for path, text in pages.items():
        for target in links_from(Path(path), text, pages, by_name):
            a, b = sorted((ids[path], ids[target]))
            edges.add((a, b))
    return {"groups": [sections[f] for f in order], "nodes": nodes, "edges": sorted(edges)}


def write(graph, docs=OUT):
    js = docs / "javascripts"
    js.mkdir(parents=True, exist_ok=True)
    (js / "graph.json").write_text(json.dumps(graph, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    shutil.copy2(SITE / "map.js", js / "map.js")
    css = docs / "stylesheets"
    css.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SITE / "map.css", css / "map.css")
    (docs / "map.md").write_text(PAGE, encoding="utf-8")


if __name__ == "__main__":
    if not OUT.is_dir():
        sys.exit("Run .github/site/prepare.py first: there's no _docs/ to map.")
    graph = build()
    write(graph)
    notes = sum(1 for n in graph["nodes"] if not n["index"])
    note_edges = sum(1 for a, b in graph["edges"]
                     if not graph["nodes"][a]["index"] and not graph["nodes"][b]["index"])
    print(f"map: {notes} notes, {note_edges} links between notes "
          f"({len(graph['nodes'])} pages and {len(graph['edges'])} links with the index pages)")

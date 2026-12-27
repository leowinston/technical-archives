"""Stage the vault for MkDocs.

Publishes exactly the notes git tracks, so a local preview matches the live
site and notes still waiting in the review queue never leak out.

For each published note it:
  - renames Index.md to index.md so it becomes its folder's landing page
  - puts blank lines around $$ blocks, which MkDocs needs and Obsidian doesn't
  - unlinks anything that points at a note or file that isn't published
    (a list item that was only such a link is dropped, and so is a heading
    left with nothing under it)
  - ends the page with a "Linked from" list: the other published notes that
    link to it, so a topic note leads to the explorations built on it
and it turns preamble.sty into the MathJax macro config, so the site renders
the same macros as Obsidian.

    python .github/site/prepare.py            # tracked files only
    python .github/site/prepare.py --all      # everything on disk (local preview)
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
SITE = Path(__file__).resolve().parent
OUT = ROOT / "_docs"
sys.path.insert(0, str(ROOT / "tools"))
from macros import preamble_macros  # noqa: E402

SKIP_DIRS = {".git", ".github", ".obsidian", ".trash", ".workspace", ".claude", ".agents", ".codex",
             ".claudian", "_docs", "_site", ".venv", "venv", "__pycache__", "tools", "node_modules"}
SKIP_NAMES = {"AGENTS.md", "requirements.txt", "preamble.sty", ".gitignore", ".DS_Store"}
SKIP_SUFFIXES = {".desmos"}
MATHJAX_VERSION = "3.2.2"

INDEX_LINK = re.compile(r"(\]\((?:[^)\s]*/)?)Index\.md")
QUOTE = re.compile(r"^((?:\s*>)*\s*)(.*)$")
FENCE = re.compile(r"^\s*(```|~~~)")
LINK = re.compile(r"(!?)\[((?:[^\[\]]|\[[^\]]*\])*)\]\(((?:[^()\s]|\([^()\s]*\))+)\)")
ONLY_LINK_ITEM = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+XDEADX(?:\s*[—–-].*)?$")
HEADING = re.compile(r"^(#{1,6})\s")
H1 = re.compile(r"^#\s+(.+?)\s*#*\s*$")
WIKILINK = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
CODE_SPAN = re.compile(r"`[^`\n]*`")


def published_files(everything: bool):
    if not everything:
        try:
            out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
            files = [ROOT / p for p in out.decode("utf-8").split("\0") if p]
        except (OSError, subprocess.CalledProcessError):
            everything = True
    if everything:
        files = [p for p in ROOT.rglob("*") if p.is_file()]
    for src in files:
        rel = src.relative_to(ROOT)
        if SKIP_DIRS & set(rel.parts) or rel.name in SKIP_NAMES or rel.suffix in SKIP_SUFFIXES:
            continue
        if src.is_file():
            yield rel


def pad_display_math(text):
    """Put blank lines around $$ blocks, keeping any > callout prefix."""
    out, in_math, in_fence = [], False, False
    lines = text.split("\n")
    for i, line in enumerate(lines):
        prefix, body = QUOTE.match(line).groups()
        if FENCE.match(body):
            in_fence = not in_fence
        stripped = body.strip()
        if in_fence or not stripped.startswith("$$") and not (in_math and stripped.endswith("$$")):
            out.append(line)
            continue
        opens = not in_math and stripped.startswith("$$")
        one_line = opens and len(stripped) > 4 and stripped.endswith("$$")
        blank = prefix.rstrip()
        if opens and out and QUOTE.match(out[-1]).group(2).strip():
            out.append(blank)
        out.append(line)
        if opens and not one_line:
            in_math = True
            continue
        in_math = False
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if QUOTE.match(nxt).group(2).strip():
            out.append(blank)
    return "\n".join(out)


def drop_dead_links(text, rel, published):
    """Unlink targets that aren't published. Returns (text, number_removed)."""
    removed = 0

    def fix(m):
        nonlocal removed
        bang, label, target = m.groups()
        path = unquote(target.split("#")[0])
        if not path or re.match(r"[a-z][a-z0-9+.-]*:", target, re.I):
            return m.group(0)
        parts = []
        for part in (rel.parent / path).parts:
            if part == "..":
                if not parts:
                    return m.group(0)  # points outside the vault; leave it
                parts.pop()
            elif part != ".":
                parts.append(part)
        if "/".join(parts) in published:
            return m.group(0)
        removed += 1
        return "XDEADX" if bang else f"XDEADX{label}XENDX"

    out, in_fence = [], False
    for line in text.split("\n"):
        if FENCE.match(QUOTE.match(line).group(2)):
            in_fence = not in_fence
        if in_fence:
            out.append(line)
            continue
        new = LINK.sub(fix, line)
        if new != line:
            # a bullet that was nothing but a dead link (or a dead image) says nothing now
            bare = re.sub(r"XDEADX.*?XENDX", "XDEADX", new)
            if ONLY_LINK_ITEM.match(bare) or bare.strip() == "XDEADX":
                continue
            new = new.replace("XDEADX", "").replace("XENDX", "")
        out.append(new)

    # drop headings whose section is now empty
    lines, keep = out, [True] * len(out)
    for i, line in enumerate(lines):
        h = HEADING.match(line)
        if not h or not removed:
            continue
        level, empty = len(h.group(1)), True
        for nxt in lines[i + 1 :]:
            h2 = HEADING.match(nxt)
            if h2 and len(h2.group(1)) <= level:
                break
            if nxt.strip() and not h2 and nxt.strip() != "---":
                empty = False
                break
        keep[i] = not empty
    return "\n".join(l for l, k in zip(lines, keep) if k), removed


def split_frontmatter(text):
    """(frontmatter, body). The frontmatter is the leading --- block, or ''."""
    if text.startswith("---\n"):
        end = text.find("\n---", 4)
        if end != -1:
            return text[4:end], text[end + 4 :]
    return "", text


def resolve(rel, target, published):
    """The published path a link from `rel` points at, or None."""
    parts = []
    for part in (rel.parent / target).parts:
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part != ".":
            parts.append(part)
    path = "/".join(parts)
    return path if path in published else None


def outgoing_links(text, rel, published, by_stem):
    """Published notes this page links to: Markdown links in the body (outside
    code) and [[wikilinks]] in the frontmatter, such as an exploration's topics:."""
    front, body = split_frontmatter(text)
    found = set()
    in_fence = False
    for line in body.split("\n"):
        if FENCE.match(QUOTE.match(line).group(2)):
            in_fence = not in_fence
        if in_fence:
            continue
        for bang, _label, target in LINK.findall(CODE_SPAN.sub("", line)):
            if bang or re.match(r"[a-z][a-z0-9+.-]*:", target, re.I):
                continue
            path = unquote(target.split("#")[0])
            if path.endswith(".md"):
                hit = resolve(rel, path, published)
                if hit:
                    found.add(hit)
    for name in WIKILINK.findall(front):
        name = name.strip()
        if not name.endswith(".md"):
            name += ".md"
        if "/" in name:
            hit = resolve(rel, name, published) or (name if name in published else None)
        else:  # Obsidian's bare [[Note]]: the one published note with that name
            same = by_stem.get(name, [])
            local = [p for p in same if Path(p).parent == rel.parent]
            hit = (local or same)[0] if len(local or same) == 1 else None
        if hit:
            found.add(hit)
    return found


def is_listing(path):
    """Index pages and the README link to everything under them, so they neither
    give nor get a Linked from entry."""
    return Path(path).name in ("Index.md", "README.md")


def page_title(text, path):
    for line in split_frontmatter(text)[1].split("\n"):
        m = H1.match(line)
        if m:
            return m.group(1)
    return Path(path).stem




def link_to(source, page):
    """Relative link from page to source, spaces as %20 like the notes write them."""
    rel = Path(os.path.relpath(source, Path(page).parent)).as_posix()
    return rel.replace(" ", "%20").replace("(", "%28").replace(")", "%29")


def linked_from(texts):
    """{page: [pages that link to it]} for every published .md page.

    A source the page already links to is left out: it's on the page already,
    usually in its own Explorations or See also list. Index pages and the README
    are left out on both sides."""
    published = set(texts)
    by_stem = {}
    for path in texts:
        by_stem.setdefault(Path(path).name, []).append(path)
    out_links = {path: outgoing_links(text, Path(path), published, by_stem) for path, text in texts.items()}
    back = {}
    for source, targets in out_links.items():
        if is_listing(source):
            continue
        for target in targets:
            if target == source or is_listing(target) or source in out_links[target]:
                continue
            back.setdefault(target, []).append(source)
    return {target: sorted(sources) for target, sources in back.items()}


def section_names(texts):
    """{folder with an Index.md: that index's title without "Index"}."""
    names = {}
    for path, text in texts.items():
        if Path(path).name == "Index.md":
            title = page_title(text, path)
            names[Path(path).parent.as_posix()] = re.sub(r"\s*[—–-]?\s*Index$", "", title).strip() or title
    return names


def section_of(path, names):
    """The nearest folder above `path` with its own Index.md (its section), or ''."""
    for folder in Path(path).parents:
        if folder.as_posix() in names:
            return folder.as_posix()
    return ""


def backlinks_block(page, sources, texts, names):
    items = []
    for source in sources:
        title = page_title(texts[source], source).replace("[", "\\[").replace("]", "\\]")
        where = ""
        section = section_of(source, names)
        if section and section != section_of(page, names):
            where = f" <span class=\"linked-from__where\">{names[section]}</span>"
        items.append(f"- [{title}]({link_to(source, page)}){where}")
    return ("\n\n---\n\n<div class=\"linked-from\" markdown>\n\n**Linked from**\n\n"
            + "\n".join(items) + "\n\n</div>\n")


def copy_vault(everything=False):
    if OUT.exists():
        shutil.rmtree(OUT)
    files = list(published_files(everything))
    published = {f.as_posix() for f in files}
    unlinked = 0
    texts = {}
    for rel in files:
        if rel.suffix == ".md":
            text, n = drop_dead_links((ROOT / rel).read_text(encoding="utf-8"), rel, published)
            unlinked += n
            texts[rel.as_posix()] = text
    back = linked_from(texts)
    names = section_names(texts)
    for rel in files:
        name = "index.md" if rel.name == "Index.md" else rel.name
        dest = OUT / rel.parent / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if rel.suffix == ".md":
            text = texts[rel.as_posix()]
            if rel.as_posix() in back:
                text = text.rstrip("\n") + backlinks_block(rel.as_posix(), back[rel.as_posix()], texts, names)
            text = INDEX_LINK.sub(r"\1index.md", text)
            dest.write_text(pad_display_math(text), encoding="utf-8")
        else:
            shutil.copy2(ROOT / rel, dest)
    return len(files), unlinked, sum(len(v) for v in back.values()), len(back)


def write_mathjax(macros):
    """MathJax config plus the library itself.

    The library is served from the site when `npm ci` has run in .github/site
    (CI always does), so math doesn't depend on a CDN being reachable. Without
    it, the page falls back to the same pinned version on jsDelivr.
    """
    js_dir = OUT / "javascripts"
    js_dir.mkdir(parents=True, exist_ok=True)
    vendored = SITE / "node_modules" / "mathjax-full" / "es5"
    if vendored.is_dir():
        # only what the page loads: the bundle, the autoloaded TeX extensions, and the web fonts
        for part in ("tex-mml-chtml.js", "input/tex/extensions", "output/chtml/fonts/woff-v2"):
            src, dest = vendored / part, js_dir / "mathjax" / part
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src, dest) if src.is_dir() else shutil.copy2(src, dest)
        loader = 'new URL("mathjax/tex-mml-chtml.js", document.currentScript.src).href'
    else:
        loader = f'"https://cdn.jsdelivr.net/npm/mathjax@{MATHJAX_VERSION}/es5/tex-mml-chtml.js"'
    (js_dir / "mathjax.js").write_text(
        "window.MathJax = {\n"
        "  tex: {\n"
        '    inlineMath: [["\\\\(", "\\\\)"]],\n'
        '    displayMath: [["\\\\[", "\\\\]"]],\n'
        "    processEscapes: true,\n"
        "    processEnvironments: true,\n"
        f"    macros: {json.dumps(macros, indent=2)}\n"
        "  },\n"
        '  options: { ignoreHtmlClass: ".*|", processHtmlClass: "arithmatex|md-nav__link|md-ellipsis", enableMenu: false }\n'
        "};\n"
        "(function () {\n"
        '  var s = document.createElement("script");\n'
        f"  s.src = {loader};\n"
        "  s.async = true;\n"
        "  document.head.appendChild(s);\n"
        "})();\n",
        encoding="utf-8",
    )
    css_dir = OUT / "stylesheets"
    css_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SITE / "extra.css", css_dir / "extra.css")


if __name__ == "__main__":
    n, unlinked, backlinks, pages = copy_vault(everything="--all" in sys.argv)
    macros = preamble_macros()
    write_mathjax(macros)
    print(f"staged {n} files in {OUT.relative_to(ROOT)}/, {len(macros)} preamble macros, "
          f"{unlinked} links to unpublished notes removed, "
          f"{backlinks} Linked from entries on {pages} pages")

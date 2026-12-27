/* The Map page: every published note as a dot, every link as a line.
 *
 * graph.json is written by graph.py at build time. The layout is a small
 * force simulation run in the page (no library, no CDN): links pull notes
 * together, every note pushes the others away, and each section has a home
 * it drifts toward, so sections stay apart. Index pages link to everything in
 * their section, so they're left out of the layout and shown, when asked for,
 * at the middle of their section.
 *
 * Mouse: drag to move, wheel to zoom, point at a dot for its name, click to
 * open it. Touch: drag, pinch, tap a dot for its name, tap it again to open.
 */
(function () {
  "use strict";

  var root = document.getElementById("ta-map");
  if (!root) return;
  // The page says where its data is, relative to the page itself, so the map
  // never depends on document.currentScript (null when a theme re-runs page
  // scripts, as Material's instant navigation would).
  var dataUrl = new URL(root.getAttribute("data-graph") || "../javascripts/graph.json", location.href);
  var canvas = root.querySelector(".ta-map__canvas");
  var ctx = canvas.getContext("2d");
  var search = root.querySelector(".ta-map__search");
  var showIndexes = root.querySelector(".ta-map__indexes");
  var countEl = root.querySelector(".ta-map__count");
  var legendEl = root.querySelector(".ta-map__legend");

  // Tableau 10: distinct on white and on Material's dark slate alike.
  var PALETTE = ["#4e79a7", "#f28e2b", "#e15759", "#76b7b2", "#59a14f",
                 "#edc948", "#b07aa1", "#ff9da7", "#9c755f", "#bab0ac"];
  var NO_SECTION = "#8a8a8a";

  var graph, nodes, edges, neighbors;
  var view = { x: 0, y: 0, k: 1 };
  var size = { w: 0, h: 0, dpr: 1 };
  var hover = null, selected = null, matches = null;
  var theme = {};

  function readTheme() {
    var css = getComputedStyle(root);
    theme.fg = css.getPropertyValue("--md-default-fg-color").trim() || "#222";
    theme.muted = css.getPropertyValue("--md-default-fg-color--lighter").trim() || "rgba(0,0,0,.3)";
    theme.faint = css.getPropertyValue("--md-default-fg-color--lightest").trim() || "rgba(0,0,0,.1)";
    theme.bg = css.getPropertyValue("--md-default-bg-color").trim() || "#fff";
    theme.accent = css.getPropertyValue("--md-accent-fg-color").trim() || "#526cfe";
    theme.font = css.getPropertyValue("--md-text-font-family").trim() || "sans-serif";
  }

  function colorOf(node) {
    return node.group === null || node.group === undefined ? NO_SECTION : PALETTE[node.group % PALETTE.length];
  }

  function radiusOf(node) { // in world units, so a dot keeps its size on screen at any zoom
    return Math.min(3 + Math.sqrt(node.degree) * 1.1, 9) / view.k;
  }

  // ── Layout ──────────────────────────────────────────────────────────────

  function seeded(seed) { // mulberry32: the same layout on every visit
    return function () {
      seed |= 0; seed = (seed + 0x6d2b79f5) | 0;
      var t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function prepare(data) {
    graph = data;
    nodes = data.nodes.map(function (n, i) {
      return { i: i, title: n.title, url: n.url, group: n.group, index: n.index,
               x: 0, y: 0, vx: 0, vy: 0, degree: 0 };
    });
    edges = data.edges.map(function (e) { return { a: nodes[e[0]], b: nodes[e[1]] }; });
    neighbors = nodes.map(function () { return []; });
    edges.forEach(function (e) {
      neighbors[e.a.i].push(e.b);
      neighbors[e.b.i].push(e.a);
      if (!e.a.index && !e.b.index) { e.a.degree++; e.b.degree++; }
    });
    var groups = data.groups.length || 1;
    var rand = seeded(20261227);
    var ring = 24 * Math.sqrt(nodes.length);
    nodes.forEach(function (n) {
      var g = n.group === null || n.group === undefined ? groups : n.group;
      var angle = (2 * Math.PI * g) / (groups + 1);
      n.hx = Math.cos(angle) * ring * 0.6;
      n.hy = Math.sin(angle) * ring * 0.6;
      n.x = n.hx + (rand() - 0.5) * ring * 0.4;
      n.y = n.hy + (rand() - 0.5) * ring * 0.4;
    });
  }

  function tick(alpha) {
    var moving = nodes.filter(function (n) { return !n.index; });
    var i, j, a, b, dx, dy, d2, d, f;
    for (i = 0; i < moving.length; i++) { // every note pushes the others away
      a = moving[i];
      for (j = i + 1; j < moving.length; j++) {
        b = moving[j];
        dx = a.x - b.x; dy = a.y - b.y;
        d2 = dx * dx + dy * dy + 0.01;
        if (d2 > 40000) continue;
        f = (500 * alpha) / d2;
        a.vx += dx * f; a.vy += dy * f; b.vx -= dx * f; b.vy -= dy * f;
      }
    }
    edges.forEach(function (e) { // links pull
      if (e.a.index || e.b.index) return;
      dx = e.b.x - e.a.x; dy = e.b.y - e.a.y;
      d = Math.sqrt(dx * dx + dy * dy) || 1;
      f = ((d - 28) / d) * 0.08 * alpha;
      e.a.vx += dx * f; e.a.vy += dy * f; e.b.vx -= dx * f; e.b.vy -= dy * f;
    });
    moving.forEach(function (n) { // and each section has a home
      n.vx += (n.hx - n.x) * 0.02 * alpha;
      n.vy += (n.hy - n.y) * 0.02 * alpha;
      n.vx *= 0.6; n.vy *= 0.6;
      n.x += n.vx; n.y += n.vy;
    });
  }

  function placeIndexes() { // an index page sits at the middle of what it lists
    nodes.forEach(function (n) {
      if (!n.index) return;
      var near = neighbors[n.i].filter(function (m) { return !m.index; });
      if (!near.length) { n.x = n.hx; n.y = n.hy; return; }
      n.x = near.reduce(function (s, m) { return s + m.x; }, 0) / near.length;
      n.y = near.reduce(function (s, m) { return s + m.y; }, 0) / near.length;
    });
  }

  function fit() {
    var shown = nodes.filter(visible);
    if (!shown.length) return;
    var minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    shown.forEach(function (n) {
      minX = Math.min(minX, n.x); maxX = Math.max(maxX, n.x);
      minY = Math.min(minY, n.y); maxY = Math.max(maxY, n.y);
    });
    var pad = 24;
    view.k = Math.min((size.w - 2 * pad) / (maxX - minX || 1), (size.h - 2 * pad) / (maxY - minY || 1), 3);
    view.x = size.w / 2 - ((minX + maxX) / 2) * view.k;
    view.y = size.h / 2 - ((minY + maxY) / 2) * view.k;
  }

  function settle() {
    var steps = 0, total = 320;
    function frame() {
      for (var s = 0; s < 8 && steps < total; s++, steps++) tick(1 - steps / total);
      placeIndexes();
      fit();
      draw();
      if (steps < total) requestAnimationFrame(frame);
    }
    frame();
  }

  // ── Drawing ─────────────────────────────────────────────────────────────

  function visible(n) { return !n.index || showIndexes.checked; }

  function focusSet() {
    var focus = hover || selected;
    if (focus) {
      var set = {};
      set[focus.i] = true;
      neighbors[focus.i].forEach(function (m) { set[m.i] = true; });
      return set;
    }
    return matches;
  }

  function draw() {
    var dpr = size.dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, size.w, size.h);
    ctx.setTransform(dpr * view.k, 0, 0, dpr * view.k, dpr * view.x, dpr * view.y);
    var focus = focusSet();
    var line = 1 / view.k;

    edges.forEach(function (e) {
      if (!visible(e.a) || !visible(e.b)) return;
      var lit = focus && focus[e.a.i] && focus[e.b.i] && (!(hover || selected) ||
        e.a === (hover || selected) || e.b === (hover || selected));
      ctx.strokeStyle = lit ? theme.accent : theme.muted;
      ctx.globalAlpha = lit ? 1 : (focus ? 0.2 : 0.5);
      ctx.lineWidth = lit ? 1.6 * line : line;
      ctx.beginPath();
      ctx.moveTo(e.a.x, e.a.y);
      ctx.lineTo(e.b.x, e.b.y);
      ctx.stroke();
    });

    ctx.globalAlpha = 1;
    nodes.forEach(function (n) {
      if (!visible(n)) return;
      var dim = focus && !focus[n.i];
      ctx.globalAlpha = dim ? 0.18 : 1;
      ctx.fillStyle = colorOf(n);
      ctx.beginPath();
      if (n.index) {
        var r = radiusOf(n) + 2 / view.k;
        ctx.rect(n.x - r, n.y - r, 2 * r, 2 * r);
      } else {
        ctx.arc(n.x, n.y, radiusOf(n), 0, 2 * Math.PI);
      }
      ctx.fill();
      if (n === hover || n === selected) {
        ctx.lineWidth = 2 * line;
        ctx.strokeStyle = theme.fg;
        ctx.stroke();
      }
    });
    ctx.globalAlpha = 1;

    // Names: the one in focus and its neighbors, the matches, or, zoomed in, the busiest notes.
    var labels = [];
    var focusNode = hover || selected;
    if (focusNode) labels = [focusNode].concat(neighbors[focusNode.i].filter(visible));
    else if (matches) labels = nodes.filter(function (n) { return matches[n.i] && visible(n); });
    else if (view.k > 1.4) labels = nodes.filter(function (n) { return visible(n) && n.degree >= 6; });
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.font = "12px " + theme.font;
    ctx.textBaseline = "middle";
    var placed = []; // names never sit on top of each other: the first one placed wins
    labels.slice(0, 60).forEach(function (n) {
      var sx = n.x * view.k + view.x, sy = n.y * view.k + view.y;
      var text = n.title.length > 48 ? n.title.slice(0, 46) + "…" : n.title;
      ctx.font = (n === focusNode ? "600 13px " : "12px ") + theme.font;
      var w = ctx.measureText(text).width;
      var lx = Math.max(6, Math.min(sx + radiusOf(n) * view.k + 6, size.w - w - 6));
      var box = { x: lx - 3, y: sy - 9, w: w + 6, h: 18 };
      var clash = placed.some(function (o) {
        return box.x < o.x + o.w && o.x < box.x + box.w && box.y < o.y + o.h && o.y < box.y + box.h;
      });
      if (clash) return;
      placed.push(box);
      ctx.fillStyle = theme.bg;
      ctx.globalAlpha = 0.85;
      ctx.fillRect(box.x, box.y, box.w, box.h);
      ctx.globalAlpha = 1;
      ctx.fillStyle = theme.fg;
      ctx.fillText(text, lx, sy);
    });
  }

  // ── Size and theme ──────────────────────────────────────────────────────

  function resize() {
    var w = root.clientWidth;
    var h = Math.max(380, Math.min(Math.round(window.innerHeight * 0.7), 760));
    if (w === size.w && h === size.h) return;
    var first = !size.w;
    size.w = w; size.h = h; size.dpr = window.devicePixelRatio || 1;
    canvas.style.width = w + "px";
    canvas.style.height = h + "px";
    canvas.width = Math.round(w * size.dpr);
    canvas.height = Math.round(h * size.dpr);
    if (nodes && !first) { fit(); draw(); }
  }

  // ── Pointer: pan, zoom, point, open ─────────────────────────────────────

  function toWorld(px, py) { return { x: (px - view.x) / view.k, y: (py - view.y) / view.k }; }

  function nodeAt(px, py) {
    var p = toWorld(px, py), best = null, bestD = Infinity;
    nodes.forEach(function (n) {
      if (!visible(n)) return;
      var dx = n.x - p.x, dy = n.y - p.y, d = Math.sqrt(dx * dx + dy * dy);
      var reach = radiusOf(n) + 6 / view.k;
      if (d < reach && d < bestD) { best = n; bestD = d; }
    });
    return best;
  }

  function zoomAt(px, py, factor) {
    var k = Math.max(0.2, Math.min(8, view.k * factor));
    view.x = px - ((px - view.x) * k) / view.k;
    view.y = py - ((py - view.y) * k) / view.k;
    view.k = k;
  }

  function open(n) {
    location.href = new URL("../" + n.url, location.href).href;
  }

  var pointers = {}, dragged = false, pinch = null;

  function local(ev) {
    var r = canvas.getBoundingClientRect();
    return { x: ev.clientX - r.left, y: ev.clientY - r.top };
  }

  canvas.addEventListener("pointerdown", function (ev) {
    canvas.setPointerCapture(ev.pointerId);
    pointers[ev.pointerId] = local(ev);
    dragged = false;
    var ids = Object.keys(pointers);
    if (ids.length === 2) {
      var a = pointers[ids[0]], b = pointers[ids[1]];
      pinch = { d: Math.hypot(a.x - b.x, a.y - b.y) };
    }
  });

  canvas.addEventListener("pointermove", function (ev) {
    var p = local(ev);
    var prev = pointers[ev.pointerId];
    if (!prev) {
      if (ev.pointerType === "mouse") {
        var n = nodeAt(p.x, p.y);
        if (n !== hover) { hover = n; canvas.style.cursor = n ? "pointer" : "grab"; draw(); }
      }
      return;
    }
    var ids = Object.keys(pointers);
    if (ids.length === 2 && pinch) {
      pointers[ev.pointerId] = p;
      var a = pointers[ids[0]], b = pointers[ids[1]];
      var d = Math.hypot(a.x - b.x, a.y - b.y);
      zoomAt((a.x + b.x) / 2, (a.y + b.y) / 2, d / (pinch.d || d));
      pinch.d = d;
      dragged = true;
    } else {
      if (Math.abs(p.x - prev.x) + Math.abs(p.y - prev.y) > 2) dragged = true;
      view.x += p.x - prev.x;
      view.y += p.y - prev.y;
      pointers[ev.pointerId] = p;
    }
    draw();
  });

  function release(ev) {
    var p = local(ev);
    var wasTap = !dragged && Object.keys(pointers).length === 1;
    delete pointers[ev.pointerId];
    if (Object.keys(pointers).length < 2) pinch = null;
    if (!wasTap || ev.type === "pointercancel") return;
    var n = nodeAt(p.x, p.y);
    if (ev.pointerType === "mouse") {
      if (n) open(n);
      return;
    }
    if (n && n === selected) { open(n); return; } // second tap opens
    selected = n;
    draw();
  }
  canvas.addEventListener("pointerup", release);
  canvas.addEventListener("pointercancel", release);
  canvas.addEventListener("pointerleave", function (ev) {
    if (ev.pointerType === "mouse" && hover) { hover = null; draw(); }
  });

  canvas.addEventListener("wheel", function (ev) {
    ev.preventDefault();
    var p = local(ev);
    zoomAt(p.x, p.y, Math.exp(-ev.deltaY * 0.0015));
    draw();
  }, { passive: false });

  // ── Search, index pages, legend ─────────────────────────────────────────

  search.addEventListener("input", function () {
    var q = search.value.trim().toLowerCase();
    if (!q) { matches = null; draw(); return; }
    matches = {};
    nodes.forEach(function (n) { if (n.title.toLowerCase().indexOf(q) !== -1) matches[n.i] = true; });
    selected = null;
    draw();
  });

  search.addEventListener("keydown", function (ev) {
    if (ev.key !== "Enter" || !matches) return;
    var first = nodes.filter(function (n) { return matches[n.i] && visible(n); })[0];
    if (!first) return;
    selected = first;
    view.k = Math.max(view.k, 2);
    view.x = size.w / 2 - first.x * view.k;
    view.y = size.h / 2 - first.y * view.k;
    draw();
  });

  showIndexes.addEventListener("change", function () { fit(); draw(); });

  function legend() {
    var items = graph.groups.map(function (name, g) {
      return '<span class="ta-map__key"><i style="background:' + PALETTE[g % PALETTE.length] + '"></i>' +
        name.replace(/[&<>]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]; }) + "</span>";
    });
    legendEl.innerHTML = items.join("");
    var notes = nodes.filter(function (n) { return !n.index; }).length;
    var links = edges.filter(function (e) { return !e.a.index && !e.b.index; }).length;
    countEl.textContent = notes + " notes, " + links + " links";
  }

  // Material switches light/dark by an attribute on <body>; redraw in the new colors.
  new MutationObserver(function () { readTheme(); if (nodes) draw(); })
    .observe(document.body, { attributes: true, attributeFilter: ["data-md-color-scheme"] });
  if (window.ResizeObserver) new ResizeObserver(resize).observe(root);
  else window.addEventListener("resize", resize);

  readTheme();
  resize();
  fetch(dataUrl).then(function (r) {
    if (!r.ok) throw new Error(r.status);
    return r.json();
  }).then(function (data) {
    prepare(data);
    legend();
    settle();
  }).catch(function () {
    countEl.textContent = "The map's data didn't load.";
  });
})();

/* Draws one chart spec (agents/charts.py) with plain SVG, no library.   drawChart(element, spec, result)
   Every text from the data goes in with textContent, never as HTML. */
const SVG = "http://www.w3.org/2000/svg";
const MAX_SERIES = 8;
const ACRONYMS = new Set(["ATM", "POS", "EFT", "CAD", "USD", "EUR", "GBP", "LCTR", "STR", "RRSP", "TFSA", "RESP", "GIC", "KYC", "AML", "NSF", "MCC", "FINTRAC"]);
const CHARTS = { kpi: "Number", gauge: "Gauge", line: "Line", area: "Area", column: "Columns", bar: "Bars", grouped: "Side by side", stacked: "Stacked", share: "100% stacked",
  pie: "Pie", donut: "Donut", treemap: "Treemap", funnel: "Funnel", heatmap: "Heatmap", scatter: "Scatter", table: "Table" };
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function el(tag, attrs = {}, text) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (text !== undefined) e.textContent = text;
  return e;
}
function svg(parent, tag, attrs = {}, text) {
  const e = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (text !== undefined) e.textContent = text;
  parent.append(e);
  return e;
}
const num = v => (v === null || v === undefined || v === "" ? null : Number(v));

function formatNumber(v, format, short = false) {
  v = num(v);
  if (v === null || Number.isNaN(v)) return "–";
  const compact = short && Math.abs(v) >= 10000;
  const digits = compact ? 1 : format === "count" ? 0 : short && Math.abs(v) >= 100 ? 0 : 2;
  const s = Math.abs(v).toLocaleString("en-CA", { notation: compact ? "compact" : "standard", maximumFractionDigits: digits,
    minimumFractionDigits: format === "money" && !short ? 2 : 0 });
  const zero = Number(Math.abs(v).toFixed(digits)) === 0 && !compact;
  return (v < 0 && !zero ? "−" : "") + (format === "money" ? "$" : "") + s + (format === "percent" ? "%" : "");
}
function formatLabel(v, x) {
  if (v === null || v === undefined) return "Not known";
  if (v === true) return "Yes";
  if (v === false) return "No";
  if (x && x.kind === "time") {
    const [y, m, d] = String(v).slice(0, 10).split("-");
    if (x.grain === "year") return y;
    return x.grain === "month" ? `${MONTHS[m - 1]} ${y}` : `${Number(d)} ${MONTHS[m - 1]} ${y}`;
  }
  const s = String(v);
  return /^[A-Z][A-Z0-9_]{2,}$/.test(s) && !ACRONYMS.has(s) ? (s[0] + s.slice(1).toLowerCase()).replaceAll("_", " ") : s; // FALSE_POSITIVE -> False positive
}

/* rows -> { labels: [...], series: [{name, color, format, values: [...]}] } */
function shape(spec, result) {
  const at = name => result.columns.indexOf(name);
  const xi = at(spec.x.column), y = spec.y[0];
  let labels, series;
  if (spec.series) {
    const si = at(spec.series), yi = at(y.column);
    const key = v => String(v);
    labels = [...new Map(result.rows.map(r => [key(r[xi]), r[xi]])).values()];
    const total = new Map();
    result.rows.forEach(r => total.set(key(r[si]), (total.get(key(r[si])) || 0) + Math.abs(num(r[yi]) || 0)));
    let names = [...total.keys()].sort(); // colour follows the name, not the size, so it stays the same after a refresh
    let rest = [];
    if (names.length > MAX_SERIES) {
      const big = [...names].sort((a, b) => total.get(b) - total.get(a)).slice(0, MAX_SERIES - 1);
      rest = names.filter(n => !big.includes(n));
      names = names.filter(n => big.includes(n));
    }
    const raw = new Map(result.rows.map(r => [key(r[si]), r[si]]));
    const cell = new Map(result.rows.map(r => [key(r[xi]) + "\u0000" + key(r[si]), num(r[yi])]));
    const get = (l, n) => cell.get(key(l) + "\u0000" + n) ?? null;
    series = names.map((n, i) => ({ name: formatLabel(raw.get(n)), color: `var(--s${i + 1})`, format: y.format, values: labels.map(l => get(l, n)) }));
    if (rest.length) series.push({ name: "Other", color: "var(--other)", format: y.format, values: labels.map(l => rest.reduce((t, n) => t + (get(l, n) || 0), 0)) });
  } else {
    labels = result.rows.map(r => r[xi]);
    series = spec.y.map((c, i) => ({ name: c.label, color: `var(--s${i + 1})`, format: c.format, values: result.rows.map(r => num(r[at(c.column)])) }));
  }
  let order = labels.map((_, i) => i);
  if (spec.x.kind === "time") order.sort((a, b) => String(labels[a] ?? "").localeCompare(String(labels[b] ?? "")));
  else if (spec.sort) {
    const size = i => series.reduce((t, s) => t + (s.values[i] || 0), 0);
    const down = series.some(s => s.values.some(v => v > 0));
    order.sort((a, b) => (down ? size(b) - size(a) : size(a) - size(b)));
  }
  else { // age bands and buckets: by their first number, "Under 25" before "25-34"
    const first = i => /^(under|less|<)/i.test(String(labels[i]));
    const from = i => +(String(labels[i]).replace(/,/g, "").match(/\d+(\.\d+)?/)?.[0] ?? Infinity);
    order.sort((a, b) => first(b) - first(a) || (from(a) === from(b) ? 0 : from(a) - from(b)));
  }
  return { labels: order.map(i => labels[i]), series: series.map(s => ({ ...s, values: order.map(i => s.values[i]) })) };
}

function ticks(lo, hi, count = 4) {
  if (lo === hi) hi = lo + 1;
  const raw = (hi - lo) / count, p = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * p).find(s => s >= raw * 0.999);
  const out = [];
  for (let i = Math.floor(lo / step + 1e-9); i <= Math.ceil(hi / step - 1e-9); i++) out.push(i * step);
  return out;
}

let tip;
function showTip(x, y, title, rows) {
  tip ??= document.body.appendChild(el("div", { class: "tip" }));
  tip.replaceChildren(el("div", { class: "muted" }, title));
  for (const r of rows) {
    const line = el("div");
    const mark = el("i");
    mark.style.background = r.color;
    line.append(mark, el("b", {}, r.value), el("span", { class: "muted" }, r.name));
    tip.append(line);
  }
  tip.hidden = false;
  const b = tip.getBoundingClientRect();
  tip.style.left = Math.max(8, x + 14 + b.width > innerWidth ? x - b.width - 14 : x + 14) + "px";
  tip.style.top = Math.max(8, Math.min(y - b.height / 2, innerHeight - b.height - 8)) + "px";
}
const hideTip = () => { if (tip) tip.hidden = true; };

const textWidth = (() => {
  const c = document.createElement("canvas").getContext("2d");
  return t => { c.font = '12px system-ui, -apple-system, "Segoe UI", sans-serif'; return c.measureText(t).width; };
})();
function fit(text, width) {
  if (textWidth(text) <= width) return text;
  while (text.length > 1 && textWidth(text + "…") > width) text = text.slice(0, -1);
  return text.trimEnd() + "…";
}
/* a bar with a rounded end on the data side and a square end on the zero line */
function barPath(x, y, w, h, side, r = 4) {
  r = Math.min(r, w / 2, h / 2);
  if (side === "top") return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
  if (side === "bottom") return `M${x},${y}V${y + h - r}Q${x},${y + h} ${x + r},${y + h}H${x + w - r}Q${x + w},${y + h} ${x + w},${y + h - r}V${y}Z`;
  if (side === "right") return `M${x},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h - r}Q${x + w},${y + h} ${x + w - r},${y + h}H${x}Z`;
  if (side === "left") return `M${x + w},${y}H${x + r}Q${x},${y} ${x},${y + r}V${y + h - r}Q${x},${y + h} ${x + r},${y + h}H${x + w}Z`;
  return `M${x},${y}H${x + w}V${y + h}H${x}Z`;
}

/* Pointer and arrow keys both choose a position; mark(i) highlights it. */
function hover(root, spec, data, locate, place, mark, rowsOf) {
  let current = null;
  const show = (i, x, y) => {
    current = i;
    mark(i);
    showTip(x, y, formatLabel(data.labels[i], spec.x), rowsOf ? rowsOf(i) : data.series.map(s => ({ color: s.color, name: s.name, value: formatNumber(s.values[i], s.format) })));
  };
  const leave = () => { current = null; mark(null); hideTip(); };
  root.addEventListener("pointermove", e => {
    const b = root.getBoundingClientRect(), i = locate(e.clientX - b.left, e.clientY - b.top);
    if (i === null) leave(); else show(i, e.clientX, e.clientY);
  });
  root.addEventListener("pointerleave", leave);
  root.addEventListener("blur", leave);
  root.addEventListener("keydown", e => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const i = current === null ? (step > 0 ? 0 : data.labels.length - 1) : Math.max(0, Math.min(data.labels.length - 1, current + step));
    const b = root.getBoundingClientRect(), [x, y] = place(i);
    show(i, b.left + x, b.top + y);
  });
}

function legend(box, data, lines) {
  if (data.series.length < 2) return;
  const l = el("div", { class: "legend" + (lines ? " lines" : "") });
  for (const s of data.series) {
    const item = el("span"), key = el("i");
    key.style.background = s.color;
    item.append(key, s.name);
    l.append(item);
  }
  box.append(l);
}

function upright(box, spec, data, width) { // line, area, column, grouped, stacked
  const type = spec.type, flat = type === "line" || type === "area", piled = type === "stacked" || type === "area", n = data.labels.length, H = 260, top = 18, bottom = 26, fmt = data.series[0].format;
  const all = data.series.flatMap(s => s.values.filter(v => v !== null));
  let hi = Math.max(0, ...all), lo = Math.min(0, ...all);
  if (piled) for (let i = 0; i < n; i++) {
    hi = Math.max(hi, data.series.reduce((t, s) => t + Math.max(0, s.values[i] || 0), 0));
    lo = Math.min(lo, data.series.reduce((t, s) => t + Math.min(0, s.values[i] || 0), 0));
  }
  if (piled) hi = Number(hi.toPrecision(6)); // 100.0001% is 100%
  const tick = ticks(lo, hi).filter(t => fmt !== "count" || Number.isInteger(t));
  lo = Math.min(lo, tick[0]); hi = Math.max(hi, tick.at(-1));
  const left = Math.max(...tick.map(t => textWidth(formatNumber(t, fmt, true)))) + 10, right = 14, w = width - left - right, h = H - top - bottom;
  const y = v => top + h - ((v - lo) / (hi - lo)) * h;
  const band = w / n, cx = i => (flat ? left + (n === 1 ? w / 2 : (i * w) / (n - 1)) : left + band * (i + 0.5));
  const root = svg(box, "svg", { height: H, viewBox: `0 0 ${width} ${H}`, tabindex: 0, role: "img", "aria-label": spec.title });
  for (const t of tick) {
    svg(root, "line", { x1: left, x2: width - right, y1: y(t), y2: y(t), stroke: t === 0 ? "var(--axis)" : "var(--grid)" });
    svg(root, "text", { x: left - 8, y: y(t) + 4, "text-anchor": "end" }, formatNumber(t, fmt, true));
  }
  const names = data.labels.map(l => formatLabel(l, spec.x));
  const isTime = spec.x.kind === "time", widest = Math.max(...names.map(textWidth));
  const every = isTime || flat ? Math.max(1, Math.ceil((widest + 12) / (w / Math.max(1, flat ? n - 1 : n)))) : 1;
  names.forEach((t, i) => {
    if (i % every) return;
    const half = textWidth(t) / 2, x = Math.max(half, Math.min(width - half, cx(i)));
    svg(root, "text", { x, y: H - 8, "text-anchor": "middle" }, every === 1 && !isTime ? fit(t, band - 6) : t);
  });

  if (flat) {
    const under = data.labels.map(() => 0); // area: every series starts on top of the one before it
    const level = data.series.map(s => s.values.map((v, i) => (type === "line" ? v : (under[i] += v || 0))));
    const cross = svg(root, "line", { y1: top, y2: top + h, stroke: "var(--axis)", visibility: "hidden" });
    const dots = data.series.map((s, k) => {
      let d = "", pen = false;
      level[k].forEach((v, i) => { if (v === null) pen = false; else { d += `${pen ? "L" : "M"}${cx(i)},${y(v)}`; pen = true; } });
      if (type === "area") {
        const floor = data.labels.map((_, i) => `L${cx(n - 1 - i)},${y(k ? level[k - 1][n - 1 - i] : 0)}`).join("");
        svg(root, "path", { d: `${d}${floor}Z`, fill: s.color, opacity: data.series.length > 1 ? 0.55 : 0.35 });
      } else if (data.series.length === 1 && !s.values.includes(null)) svg(root, "path", { d: `${d}L${cx(n - 1)},${y(0)}L${cx(0)},${y(0)}Z`, fill: s.color, opacity: 0.1 });
      svg(root, "path", { d, fill: "none", stroke: s.color, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" });
      return svg(root, "circle", { r: 4, fill: s.color, stroke: "var(--surface)", "stroke-width": 2, visibility: "hidden" });
    });
    hover(root, spec, data, px => Math.max(0, Math.min(n - 1, Math.round(((px - left) / w) * (n - 1)))), i => [cx(i), top + h / 3], i => {
      cross.setAttribute("visibility", i === null ? "hidden" : "visible");
      if (i !== null) { cross.setAttribute("x1", cx(i)); cross.setAttribute("x2", cx(i)); }
      data.series.forEach((s, k) => {
        const v = i === null ? null : level[k][i];
        dots[k].setAttribute("visibility", v === null ? "hidden" : "visible");
        if (v !== null) { dots[k].setAttribute("cx", cx(i)); dots[k].setAttribute("cy", y(v)); }
      });
    });
    return;
  }

  const k = data.series.length, groups = [];
  const bar = type === "grouped" ? Math.max(1.5, Math.min(24, (band * 0.8 - 2 * (k - 1)) / k)) : Math.max(1.5, Math.min(24, band * 0.7));
  // a value on every column or on none: some with and some without looks like missing data
  const labelled = type === "column" && data.series[0].values.every(v => v === null || textWidth(formatNumber(v, fmt, true)) < band - 4);
  for (let i = 0; i < n; i++) {
    const g = svg(root, "g");
    groups.push(g);
    let up = 0, down = 0;
    const drawn = data.series.map((s, j) => ({ s, j, v: s.values[i] })).filter(p => p.v);
    drawn.forEach((p, order) => {
      if (type === "stacked") {
        const from = p.v > 0 ? up : down, to = from + p.v;
        if (p.v > 0) up = to; else down = to;
        const last = !drawn.slice(order + 1).some(q => q.v > 0 === p.v > 0);
        const a = Math.min(y(from), y(to)), size = Math.abs(y(from) - y(to)), gap = from !== 0 && size > 3 ? 2 : 0;
        svg(g, "path", { d: barPath(cx(i) - bar / 2, a, bar, Math.max(0.5, size - gap), last ? (p.v > 0 ? "top" : "bottom") : ""), fill: p.s.color });
      } else {
        const x = type === "grouped" ? cx(i) - (k * bar + (k - 1) * 2) / 2 + p.j * (bar + 2) : cx(i) - bar / 2;
        svg(g, "path", { d: barPath(x, Math.min(y(0), y(p.v)), bar, Math.max(0.5, Math.abs(y(p.v) - y(0))), p.v > 0 ? "top" : "bottom"), fill: p.s.color });
      }
    });
    if (labelled && data.series[0].values[i] !== null) {
      const v = data.series[0].values[i], t = formatNumber(v, fmt, true);
      svg(root, "text", { class: "value", x: cx(i), y: v >= 0 ? y(v) - 6 : y(v) + 14, "text-anchor": "middle" }, t);
    }
  }
  hover(root, spec, data, px => (px < left || px > width - right ? null : Math.min(n - 1, Math.floor((px - left) / band))), i => [cx(i), top + h / 3],
    i => groups.forEach((g, j) => g.setAttribute("opacity", i === null || i === j ? 1 : 0.45)));
}

function sideways(box, spec, data, width) { // bar
  const n = data.labels.length, row = 30, H = n * row + 4, s = data.series[0];
  const names = data.labels.map(l => formatLabel(l, spec.x)), values = s.values.map(v => formatNumber(v, s.format, true));
  const left = Math.min(width * 0.4, Math.max(...names.map(textWidth)) + 12), room = Math.max(...values.map(textWidth)) + 10;
  const hi = Math.max(0, ...s.values), lo = Math.min(0, ...s.values), start = left + (lo < 0 ? room : 0), w = Math.max(10, width - start - room);
  const x = v => start + ((v - lo) / (hi - lo || 1)) * w;
  const root = svg(box, "svg", { height: H, viewBox: `0 0 ${width} ${H}`, tabindex: 0, role: "img", "aria-label": spec.title });
  const bars = s.values.map((v, i) => {
    const mid = i * row + row / 2 + 2;
    svg(root, "text", { x: left - 10, y: mid + 4, "text-anchor": "end" }, fit(names[i], left - 12));
    const g = svg(root, "g");
    if (v) svg(g, "path", { d: barPath(Math.min(x(0), x(v)), mid - 9, Math.max(1, Math.abs(x(v) - x(0))), 18, v > 0 ? "right" : "left"), fill: s.color });
    svg(root, "text", { class: "value", x: v < 0 ? x(v) - 6 : x(v || 0) + 6, y: mid + 4, "text-anchor": v < 0 ? "end" : "start" }, values[i]);
    return g;
  });
  svg(root, "line", { x1: x(0), x2: x(0), y1: 0, y2: H, stroke: "var(--axis)" });
  hover(root, spec, data, (_, py) => Math.max(0, Math.min(n - 1, Math.floor((py - 2) / row))), i => [x(Math.max(0, s.values[i])), i * row + row / 2],
    i => bars.forEach((g, j) => g.setAttribute("opacity", i === null || i === j ? 1 : 0.45)));
}

/* ---------- parts of a whole: pie, donut, treemap, funnel ---------- */
function parts(spec, data, most) {
  const s = data.series[0];
  let items = data.labels.map((l, i) => ({ name: formatLabel(l, spec.x), value: s.values[i] || 0 })).filter(p => p.value > 0);
  const size = [...items].sort((a, b) => b.value - a.value), rest = items.length > most ? size.slice(most - 1) : [];
  if (rest.length) items = [...items.filter(p => !rest.includes(p)), { name: `Other (${rest.length})`, value: rest.reduce((t, p) => t + p.value, 0), other: true }];
  const names = items.filter(p => !p.other).map(p => p.name).sort(); // colour follows the name, so it stays the same after a refresh
  const total = items.reduce((t, p) => t + p.value, 0);
  return items.map(p => ({ ...p, color: p.other ? "var(--other)" : `var(--s${(names.indexOf(p.name) % MAX_SERIES) + 1})`, part: p.value / total, text: formatNumber(p.value, s.format, true), total }));
}
const percent = v => (v > 0 && v < 0.001 ? "<0.1%" : formatNumber(Math.round(v * 1000) / 10, "percent"));
const tipOf = (items, format) => i => [{ color: items[i].color, name: percent(items[i].part), value: formatNumber(items[i].value, format) }];
const named = items => ({ labels: items.map(p => p.name), series: [] });

function round(box, spec, data, width) { // pie, donut
  const items = parts(spec, data, MAX_SERIES), format = data.series[0].format, size = Math.min(230, width), R = size / 2 - 3, hole = spec.type === "donut" ? R * 0.62 : 0, c = size / 2;
  const wrap = el("div", { class: "round" }), list = el("div", { class: "slices" });
  const root = svg(wrap, "svg", { height: size, viewBox: `0 0 ${size} ${size}`, tabindex: 0, role: "img", "aria-label": spec.title, style: `width:${size}px` });
  const at = (a, r) => `${c + r * Math.sin(a)},${c - r * Math.cos(a)}`;
  let from = 0;
  const slices = items.map(p => {
    const to = from + Math.min(p.part, 0.99999) * 2 * Math.PI, big = to - from > Math.PI ? 1 : 0;
    p.from = from; p.to = to;
    from = to;
    return svg(root, "path", { fill: p.color, stroke: "var(--surface)", "stroke-width": items.length > 1 ? 2 : 0,
      d: `M${at(p.from, R)}A${R},${R} 0 ${big} 1 ${at(to, R)}L${at(to, hole)}` + (hole ? `A${hole},${hole} 0 ${big} 0 ${at(p.from, hole)}Z` : "Z") });
  });
  if (hole) {
    svg(root, "text", { x: c, y: c + 4, "text-anchor": "middle", class: "middle" }, formatNumber(items[0].total, format, true));
    svg(root, "text", { x: c, y: c + 22, "text-anchor": "middle" }, "Total");
  }
  const rows = items.map(p => {
    const row = el("div"), key = el("i");
    key.style.background = p.color;
    row.append(key, el("span", {}, p.name), el("b", {}, p.text), el("span", { class: "muted" }, percent(p.part)));
    list.append(row);
    return row;
  });
  if (!hole) {
    const row = el("div", { class: "sum" });
    row.append(el("i"), el("span", {}, "Total"), el("b", {}, formatNumber(items[0].total, format, true)), el("span"));
    list.append(row);
  }
  wrap.append(list);
  box.append(wrap);
  hover(root, { x: null }, named(items), (px, py) => {
    const dx = px - c, dy = py - c, r = Math.hypot(dx, dy), a = (Math.atan2(dx, -dy) + 2 * Math.PI) % (2 * Math.PI);
    if (r > R || r < hole) return null;
    const i = items.findIndex(p => a >= p.from && a <= p.to);
    return i < 0 ? null : i;
  }, i => { const a = (items[i].from + items[i].to) / 2; return [c + R * 0.8 * Math.sin(a), c - R * 0.8 * Math.cos(a)]; },
  i => [slices, rows].forEach(set => set.forEach((e, j) => (e.style.opacity = i === null || i === j ? 1 : 0.4))), tipOf(items, format));
}

const shade = part => `color-mix(in srgb, var(--s1) ${Math.round(14 + 58 * part)}%, var(--surface))`; // light to strong, dark enough for white text

function treemap(box, spec, data, width) {
  const items = parts(spec, data, 30).sort((a, b) => b.value - a.value), format = data.series[0].format, H = 280, top = Math.max(...items.map(p => p.value));
  const root = svg(box, "svg", { height: H, viewBox: `0 0 ${width} ${H}`, tabindex: 0, role: "img", "aria-label": spec.title });
  let area = { x: 0, y: 0, w: width, h: H }, left = items.map(p => ({ p, a: p.part * width * H }));
  while (left.length) { // squarified: fill the short side, take the next item only while the boxes get less narrow
    const side = Math.max(1, Math.min(area.w, area.h));
    const worst = row => { const s = row.reduce((t, q) => t + q.a, 0); return Math.max(...row.map(q => Math.max((side * side * q.a) / (s * s), (s * s) / (side * side * q.a)))); };
    let k = 1;
    while (k < left.length && worst(left.slice(0, k + 1)) <= worst(left.slice(0, k))) k++;
    const row = left.splice(0, k), sum = row.reduce((t, q) => t + q.a, 0), thick = sum / side;
    let along = 0;
    for (const { p, a } of row) {
      const long = a / thick;
      Object.assign(p, area.w >= area.h ? { x: area.x, y: area.y + along, w: thick, h: long } : { x: area.x + along, y: area.y, w: long, h: thick });
      along += long;
    }
    area = area.w >= area.h ? { x: area.x + thick, y: area.y, w: area.w - thick, h: area.h } : { x: area.x, y: area.y + thick, w: area.w, h: area.h - thick };
  }
  const tiles = items.map(p => {
    p.color = p.other ? "var(--other)" : "var(--s1)";
    const g = svg(root, "g");
    svg(g, "rect", { x: p.x + 1, y: p.y + 1, width: Math.max(0.5, p.w - 2), height: Math.max(0.5, p.h - 2), rx: Math.min(4, p.w / 4, p.h / 4), fill: p.other ? "var(--grid)" : shade(p.value / top) });
    if (p.w > 44 && p.h > 22) svg(g, "text", { class: "value", x: p.x + 9, y: p.y + 19 }, fit(p.name, p.w - 16));
    if (p.w > 44 && p.h > 40 && textWidth(p.text) < p.w - 16) svg(g, "text", { class: "value", x: p.x + 9, y: p.y + 35, opacity: 0.8 }, p.text);
    return g;
  });
  hover(root, { x: null }, named(items), (px, py) => { const i = items.findIndex(p => px >= p.x && px < p.x + p.w && py >= p.y && py < p.y + p.h); return i < 0 ? null : i; },
    i => [items[i].x + items[i].w / 2, items[i].y + items[i].h / 2], i => tiles.forEach((g, j) => g.setAttribute("opacity", i === null || i === j ? 1 : 0.5)), tipOf(items, format));
}

function funnel(box, spec, data, width) {
  const items = parts(spec, data, 12).sort((a, b) => b.value - a.value), format = data.series[0].format, row = 38, H = items.length * row, top = items[0].value;
  items.forEach(p => (p.color = "var(--s1)"));
  const left = Math.min(width * 0.35, Math.max(...items.map(p => textWidth(p.name))) + 14), room = Math.max(...items.map(p => textWidth(p.text))) + 12, w = Math.max(20, width - left - room);
  const root = svg(box, "svg", { height: H, viewBox: `0 0 ${width} ${H}`, tabindex: 0, role: "img", "aria-label": spec.title });
  const bars = items.map((p, i) => {
    const long = Math.max(2, (p.value / top) * w), next = Math.max(2, ((items[i + 1] || p).value / top) * w), x = left + w / 2, y = i * row + 2, g = svg(root, "g");
    if (i < items.length - 1) svg(g, "path", { d: `M${x - long / 2},${y + 24}L${x + long / 2},${y + 24}L${x + next / 2},${y + row}L${x - next / 2},${y + row}Z`, fill: "var(--s1)", opacity: 0.2 });
    svg(g, "rect", { x: x - long / 2, y, width: long, height: 24, rx: Math.min(4, long / 2), fill: "var(--s1)" });
    svg(root, "text", { x: left - 12, y: y + 16, "text-anchor": "end" }, fit(p.name, left - 14));
    svg(root, "text", { class: "value", x: width, y: y + 16, "text-anchor": "end" }, p.text);
    return g;
  });
  hover(root, { x: null }, named(items), (_, py) => Math.max(0, Math.min(items.length - 1, Math.floor(py / row))), i => [left + w / 2, i * row + 14],
    i => bars.forEach((g, j) => g.setAttribute("opacity", i === null || i === j ? 1 : 0.45)), tipOf(items, format));
}

/* ---------- heatmap: columns are the dates when there are dates, otherwise the shorter side ---------- */
function heatmap(box, spec, data, width) {
  const time = spec.x.kind === "time", format = data.series[0].format, xs = data.labels.map(l => formatLabel(l, spec.x)), ss = data.series.map(s => s.name);
  const across = time ? xs : ss, down = time ? ss : xs, value = (a, d) => (time ? data.series[d].values[a] : data.series[a].values[d]);
  const all = data.series.flatMap(s => s.values.filter(v => v !== null)), lo = Math.min(...all), hi = Math.max(...all);
  const left = Math.min(width * 0.35, Math.max(...down.map(textWidth)) + 12), cw = (width - left) / across.length, ch = 30, H = down.length * ch + 24;
  const root = svg(box, "svg", { height: H, viewBox: `0 0 ${width} ${H}`, tabindex: 0, role: "img", "aria-label": spec.title });
  const texts = across.map((_, a) => down.map((_, d) => (value(a, d) === null ? "" : formatNumber(value(a, d), format, true)))), fits = texts.flat().every(t => textWidth(t) < cw - 6);
  down.forEach((t, d) => svg(root, "text", { x: left - 10, y: d * ch + 19, "text-anchor": "end" }, fit(t, left - 12)));
  const every = time ? Math.max(1, Math.ceil((Math.max(...across.map(textWidth)) + 10) / cw)) : 1;
  across.forEach((t, a) => a % every || svg(root, "text", { x: Math.min(width - (every > 1 ? textWidth(t) / 2 : 0), left + cw * (a + 0.5)), y: H - 6, "text-anchor": "middle" }, every === 1 ? fit(t, cw - 4) : t));
  const cells = [];
  down.forEach((_, d) => across.forEach((_, a) => {
    const v = value(a, d), g = svg(root, "g"), x = left + a * cw;
    svg(g, "rect", { x: x + 1, y: d * ch + 1, width: Math.max(0.5, cw - 2), height: ch - 2, rx: 3, fill: v === null ? "none" : shade(hi === lo ? 0.5 : (v - lo) / (hi - lo)), stroke: v === null ? "var(--grid)" : "none" });
    if (fits && v !== null) svg(g, "text", { class: "value", x: x + cw / 2, y: d * ch + 19, "text-anchor": "middle" }, texts[a][d]);
    cells.push(g);
  }));
  const n = across.length, cell = i => [i % n, Math.floor(i / n)];
  hover(root, { x: null }, { labels: cells.map((_, i) => `${down[cell(i)[1]]}, ${across[cell(i)[0]]}`) },
    (px, py) => (px < left || px >= width || py >= down.length * ch || py < 0 ? null : Math.floor(py / ch) * n + Math.min(n - 1, Math.floor((px - left) / cw))),
    i => [left + cw * (cell(i)[0] + 0.5), cell(i)[1] * ch + ch / 2], i => cells.forEach((g, j) => g.setAttribute("opacity", i === null || i === j ? 1 : 0.55)),
    i => [{ color: "var(--s1)", name: spec.y[0].label, value: formatNumber(value(...cell(i)), format) }]);
}

/* ---------- scatter: two numbers per row ---------- */
function scatter(box, spec, result, width) {
  const [a, b] = spec.xy.columns, at = c => result.columns.indexOf(c), ni = spec.xy.name ? at(spec.xy.name) : -1;
  const dots = result.rows.map(r => ({ x: num(r[at(a.column)]), y: num(r[at(b.column)]), name: ni < 0 ? "" : formatLabel(r[ni], spec.x && spec.x.column === spec.xy.name ? spec.x : /^\d{4}-\d\d-\d\d/.test(r[ni]) ? { kind: "time", grain: "day" } : null) })).filter(p => p.x !== null && p.y !== null);
  if (!dots.length) return box.append(el("p", { class: "muted" }, "No data for this right now."));
  const range = k => { const v = dots.map(p => p[k]), lo = Math.min(...v), hi = Math.max(...v); return ticks(lo > 0 && lo < (hi - lo) * 0.5 ? 0 : lo, hi); };
  const tx = range("x"), ty = range("y"), H = 300, top = 26, bottom = 44, left = Math.max(...ty.map(t => textWidth(formatNumber(t, b.format, true)))) + 10, right = 16, w = width - left - right, h = H - top - bottom;
  const X = v => left + ((v - tx[0]) / (tx.at(-1) - tx[0])) * w, Y = v => top + h - ((v - ty[0]) / (ty.at(-1) - ty[0])) * h;
  const root = svg(box, "svg", { height: H, viewBox: `0 0 ${width} ${H}`, tabindex: 0, role: "img", "aria-label": spec.title });
  for (const t of ty) {
    svg(root, "line", { x1: left, x2: width - right, y1: Y(t), y2: Y(t), stroke: "var(--grid)" });
    svg(root, "text", { x: left - 8, y: Y(t) + 4, "text-anchor": "end" }, formatNumber(t, b.format, true));
  }
  tx.forEach((t, i) => i % (w / tx.length < 60 ? 2 : 1) || svg(root, "text", { x: X(t), y: H - bottom + 18, "text-anchor": "middle" }, formatNumber(t, a.format, true)));
  svg(root, "text", { x: 0, y: 12 }, b.label + " ↑");
  svg(root, "text", { x: width - right, y: H - 6, "text-anchor": "end" }, a.label + " →");
  const marks = dots.map(p => svg(root, "circle", { cx: X(p.x), cy: Y(p.y), r: dots.length > 150 ? 3 : 5, fill: "var(--s1)", "fill-opacity": 0.75, stroke: "var(--surface)" }));
  if (dots.length <= 15 && ni >= 0) dots.forEach((p, i) => { // a name next to a dot, unless it would sit on another name or dot
    const x = X(p.x) + 9, y = Y(p.y) + 4, t = fit(p.name, 110), wide = textWidth(t);
    if (x + wide < width && !dots.some((q, j) => j !== i && Math.abs(Y(q.y) + 4 - y) < 13 && X(q.x) + 9 > x - 14 - textWidth(q.name) && X(q.x) - 6 < x + wide)) svg(root, "text", { x, y }, t);
  });
  hover(root, { x: null }, { labels: dots.map(p => p.name || "Row") }, (px, py) => {
    let best = null, near = 28;
    dots.forEach((p, i) => { const d = Math.hypot(X(p.x) - px, Y(p.y) - py); if (d < near) { near = d; best = i; } });
    return best;
  }, i => [X(dots[i].x), Y(dots[i].y)], i => marks.forEach((m, j) => m.setAttribute("opacity", i === null || i === j ? 1 : 0.35)),
  i => [{ color: "var(--s1)", name: a.label, value: formatNumber(dots[i].x, a.format) }, { color: "var(--s1)", name: b.label, value: formatNumber(dots[i].y, b.format) }]);
}

function gauge(box, spec, result) {
  const y = spec.y[0], v = num(result.rows[0][result.columns.indexOf(y.column)]), part = Math.max(0, Math.min(100, v || 0)) / 100, W = 220, H = 128, c = 110, base = 112, R = 92;
  const root = svg(box, "svg", { height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${spec.title}: ${formatNumber(v, y.format)}`, style: "max-width:220px" });
  const arc = p => `M${c - R},${base}A${R},${R} 0 0 1 ${c - R * Math.cos(Math.PI * p)},${base - R * Math.sin(Math.PI * p)}`;
  svg(root, "path", { d: arc(1), fill: "none", stroke: "var(--grid)", "stroke-width": 16, "stroke-linecap": "round" });
  if (part > 0) svg(root, "path", { d: arc(part), fill: "none", stroke: "var(--s1)", "stroke-width": 16, "stroke-linecap": "round" });
  svg(root, "text", { class: "middle", x: c, y: base - 14, "text-anchor": "middle" }, formatNumber(v, y.format));
  svg(root, "text", { x: c, y: base + 6, "text-anchor": "middle" }, "of 100%");
}

function headline(v, format) { // 1.2M, 245,824 or 33.13: a big number needs no cents
  const size = Math.abs(num(v));
  if (size >= 1e6) return formatNumber(v, format, true);
  return size >= 1000 ? formatNumber(Math.round(v), format).replace(/\.00$/, "") : formatNumber(v, format);
}

function drawKpi(box, spec, result) {
  const wrap = el("div", { class: "kpis" }), r = result.rows[0], used = spec.y.map(y => y.column);
  const about = result.columns.map((c, i) => [c, r[i]]).filter(([c]) => !used.includes(c)).map(([, v]) => formatLabel(v));
  for (const y of spec.y) {
    const k = el("div", { class: "kpi" }), v = r[result.columns.indexOf(y.column)];
    k.append(el("b", { title: formatNumber(v, y.format) }, headline(v, y.format)));
    k.append(el("span", { class: "muted" }, about.length ? about.join(", ") : y.label));
    wrap.append(k);
  }
  box.append(wrap);
}

function drawTable(box, spec, result) {
  const formats = Object.fromEntries((spec.y || []).map(y => [y.column, y.format]));
  const isNumber = result.columns.map((c, i) => c in formats || (!/_id$/.test(c) && result.rows.some(r => typeof r[i] === "number") && result.rows.every(r => r[i] === null || typeof r[i] === "number")));
  const wrap = el("div", { class: "scroll", tabindex: 0 }), t = el("table"), head = el("tr"), body = el("tbody");
  result.columns.forEach((c, i) => head.append(el("th", { scope: "col", ...(isNumber[i] ? { class: "n" } : {}) }, c.replaceAll("_", " "))));
  for (const r of result.rows) {
    const tr = el("tr");
    r.forEach((v, i) => {
      const x = spec.x && spec.x.column === result.columns[i] ? spec.x : /^\d{4}-\d{2}-\d{2}(T|$)/.test(v) ? { kind: "time", grain: "day" } : null;
      tr.append(el("td", isNumber[i] ? { class: "n" } : {}, isNumber[i] ? formatNumber(v, formats[result.columns[i]] || "number") : formatLabel(v, x)));
    });
    body.append(tr);
  }
  const thead = el("thead");
  thead.append(head);
  t.append(thead, body);
  wrap.append(t);
  box.append(wrap);
  if (result.truncated) box.append(el("p", { class: "muted" }, `Only the first ${result.rows.length} rows are shown.`));
}

function drawChart(box, spec, result) {
  box.replaceChildren();
  hideTip();
  if (!result.rows.length) return box.append(el("p", { class: "muted" }, "No data for this right now."));
  const has = [spec.x && spec.x.column, spec.series, ...spec.y.map(y => y.column)].filter(Boolean).every(c => result.columns.includes(c));
  if (spec.type === "table" || !has || !spec.y.length) return drawTable(box, spec, result);
  if (spec.type === "kpi") return drawKpi(box, spec, result);
  if (spec.type === "gauge") return result.rows.length === 1 ? gauge(box, spec, result) : drawTable(box, spec, result);
  const width = Math.max(240, box.clientWidth);
  if (spec.type === "scatter") return spec.xy && spec.xy.columns.every(c => result.columns.includes(c.column)) ? scatter(box, spec, result, width) : drawTable(box, spec, result);
  if (!spec.x) return drawTable(box, spec, result);
  const data = shape(spec, result), values = data.series.flatMap(s => s.values);
  const whole = { pie: round, donut: round, treemap, funnel }[spec.type];
  if (whole) // a refresh can bring a negative number, and that has no slice
    return (values.some(v => v < 0) || !values.some(v => v > 0) ? sideways : whole)(box, spec, data, width);
  if (spec.type === "heatmap") return values.some(v => v !== null) ? heatmap(box, spec, data, width) : drawTable(box, spec, result);
  legend(box, data, spec.type === "line");
  if (spec.type === "share") {
    const total = data.labels.map((_, i) => data.series.reduce((t, s) => t + Math.max(0, s.values[i] || 0), 0));
    const parts = { ...data, series: data.series.map(s => ({ ...s, format: "percent", values: s.values.map((v, i) => (total[i] ? Math.round((v || 0) / total[i] * 1e6) / 1e4 : null)) })) };
    return upright(box, { ...spec, type: "stacked" }, parts, width);
  }
  (spec.type === "bar" ? sideways : upright)(box, spec, data, width);
}

/*
 * 2.5D isometric scale model of the release bench, as typed SVG-string builders.
 * Projection 30 degrees: x = (X - Y)·cos30, y = (X + Y)·sin30 - Z.
 * Leaders exit sideways and elbow to a label column; `crossings` counts leader
 * samples that fall inside a face of any part other than the one it labels.
 * The figure is only acceptable when crossings === 0.
 */

export const T = {
  page: "#f4ede1",
  paper: "#fbf8f2",
  sand: "#ece4d5",
  line: "#dccfba",
  ink: "#211a16",
  muted: "#54493f",
  ctl: "#8f7d69",
  esp: "#3a2e26",
  peach: "#e3b98f",
  rust: "#9b4019",
  plate: "#e8e0d5",
  hi: "#fffdf8",
  tint: "rgba(155,64,25,.12)",
  contact: "rgba(58,46,38,.10)",
} as const;

const MONO = "'JetBrains Mono', ui-monospace, monospace";
const SANS = "'Inter Tight', system-ui, sans-serif";
const CO = 0.8660254;
/** Smallest label size on screen, in CSS px. */
export const MIN_LABEL_PX = 13;
/** Label font size in model units. */
export const LABEL_FS = 14;

export type Pt = [number, number];
type BBox = [number, number, number, number];

export type Part = {
  id: string;
  kind?: "box" | "cyl" | "ghost";
  x: number;
  y: number;
  z: number;
  a: number;
  b: number;
  h: number;
  dy?: number;
  lift?: number;
  label?: string;
  note?: string;
  tag?: string;
  source?: string;
  tone?: "esp";
  side?: "left" | "right";
  sx?: number;
  sz?: number;
  tx?: number;
  ty?: number;
  slots?: number;
  rings?: number;
  open?: boolean;
  lens?: boolean;
};

export type ModelSpec = {
  alt: string;
  focus: string;
  focusName: string;
  parts: Part[];
  focusGroup?: string[];
};

export type ModelOptions = {
  /** Explode factor, 0 (assembled) to 1 (exploded). */
  t?: number;
  focus?: string;
  labels?: boolean;
  /** Label only this part (used for the phone detail crop). */
  only?: string;
  /** Prefix for clip-path ids, so several figures on one page never collide. */
  idPrefix?: string;
};

export type ModelResult = {
  W: number;
  H: number;
  vb: [number, number, number, number];
  crossings: number;
  fbox: BBox | null;
  inner: string;
};

type BoxGeom = { kind: "box"; top: Pt[]; L: Pt[]; R: Pt[]; faces: Pt[][]; anchor: Pt; side: string; bbox: BBox };
type CylGeom = { kind: "cyl"; c0: Pt; c1: Pt; rx: number; ry: number; faces: Pt[][]; anchor: Pt; side: string; bbox: BBox };
type Geom = BoxGeom | CylGeom;

export const f1 = (v: number) => Math.round(v * 10) / 10;
export const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c] as string);

const iso = (X: number, Y: number, Z = 0): Pt => [(X - Y) * CO, (X + Y) * 0.5 - Z];
const poly = (ps: Pt[]) => "M" + ps.map((q) => f1(q[0]) + " " + f1(q[1])).join("L") + "Z";
const ellPath = (cx: number, cy: number, rx: number, ry: number) =>
  `M${f1(cx - rx)} ${f1(cy)}a${f1(rx)} ${f1(ry)} 0 1 0 ${f1(2 * rx)} 0a${f1(rx)} ${f1(ry)} 0 1 0 ${f1(-2 * rx)} 0Z`;
function ellPts(cx: number, cy: number, rx: number, ry: number, a0: number, a1: number, n: number): Pt[] {
  const o: Pt[] = [];
  for (let i = 0; i <= n; i++) {
    const a = a0 + ((a1 - a0) * i) / n;
    o.push([cx + rx * Math.cos(a), cy + ry * Math.sin(a)]);
  }
  return o;
}
const lerp = (A: Pt, B: Pt, t: number): Pt => [A[0] + (B[0] - A[0]) * t, A[1] + (B[1] - A[1]) * t];

type PathOpt = { fill?: string; stroke?: string; sw?: number; dash?: string | null; clip?: string; op?: number };
function path(d: string, o: PathOpt = {}) {
  return (
    `<path d="${d}" fill="${o.fill || "none"}" stroke="${o.stroke || "none"}" stroke-width="${o.sw || 0}"` +
    (o.dash ? ` stroke-dasharray="${o.dash}"` : "") +
    (o.clip ? ` clip-path="url(#${o.clip})"` : "") +
    (o.op != null ? ` opacity="${o.op}"` : "") +
    ' stroke-linejoin="round" stroke-linecap="round"/>'
  );
}
type TextOpt = { ff?: string; fs?: number; fw?: number; fill?: string; anchor?: string; ls?: number };
function text(x: number, y: number, t: string, o: TextOpt = {}) {
  return (
    `<text x="${f1(x)}" y="${f1(y)}" font-family="${o.ff || MONO}" font-size="${o.fs || LABEL_FS}" font-weight="${o.fw || 400}" fill="${o.fill || T.ink}" text-anchor="${o.anchor || "start"}"` +
    (o.ls ? ` letter-spacing="${o.ls}"` : "") +
    ` style="font-variant-numeric:tabular-nums lining-nums">${esc(t)}</text>`
  );
}
function bboxOf(ps: Pt[]): BBox {
  const b: BBox = [1e9, 1e9, -1e9, -1e9];
  for (const q of ps) {
    b[0] = Math.min(b[0], q[0]);
    b[1] = Math.min(b[1], q[1]);
    b[2] = Math.max(b[2], q[0]);
    b[3] = Math.max(b[3], q[1]);
  }
  return b;
}
const union = (a: BBox, b: BBox): BBox => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])];

export function inPoly(pt: Pt, vs: Pt[]) {
  const [x, y] = pt;
  let ins = false;
  for (let i = 0, j = vs.length - 1; i < vs.length; j = i++) {
    const [xi, yi] = vs[i], [xj, yj] = vs[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) ins = !ins;
  }
  return ins;
}

function geom(pt: Part, z: number): Geom {
  const { x, y, a, b, h } = pt;
  if (pt.kind === "cyl") {
    const cx = x + a / 2, cy = y + b / 2, r = Math.min(a, b) / 2, rx = r * 1.2247, ry = r * 0.7071;
    const c0 = iso(cx, cy, z), c1 = iso(cx, cy, z + h);
    const body: Pt[] = [[c1[0] - rx, c1[1]], [c0[0] - rx, c0[1]], ...ellPts(c0[0], c0[1], rx, ry, Math.PI, 0, 24).slice(1), [c1[0] + rx, c1[1]]];
    const top = ellPts(c1[0], c1[1], rx, ry, 0, Math.PI * 2, 32);
    const side = pt.side || "right";
    const ax = side === "right" ? c0[0] + rx * 0.92 : c0[0] - rx * 0.92;
    return { kind: "cyl", c0, c1, rx, ry, faces: [body, top], anchor: [ax, (c0[1] + c1[1]) / 2], side, bbox: bboxOf(body.concat(top)) };
  }
  const top = [iso(x, y, z + h), iso(x + a, y, z + h), iso(x + a, y + b, z + h), iso(x, y + b, z + h)];
  const L = [iso(x, y + b, z + h), iso(x + a, y + b, z + h), iso(x + a, y + b, z), iso(x, y + b, z)];
  const R = [iso(x + a, y, z + h), iso(x + a, y + b, z + h), iso(x + a, y + b, z), iso(x + a, y, z)];
  const side = pt.side || "right";
  const anchor = side === "right" ? iso(x + a, y + b * 0.12, z + h * 0.3) : iso(x + a * 0.12, y + b, z + h * 0.3);
  return { kind: "box", top, L, R, faces: [L, R, top], anchor, side, bbox: bboxOf([...top, ...L, ...R]) };
}

function drawPart(g: Geom, pt: Part, focus: boolean, defs: string[], clipId: string) {
  const o: string[] = [];
  const st = pt.kind === "ghost" ? T.ctl : focus ? T.rust : T.ink, sw = focus ? 2 : 1.5;
  if (pt.kind === "ghost" && g.kind === "box") {
    const hull = [g.top[0], g.top[1], g.R[3], g.R[2], g.L[3], g.L[0]], bb = g.bbox;
    let hd = "";
    defs.push(`<clipPath id="${clipId}"><path d="${poly(hull)}"/></clipPath>`);
    for (let k = bb[0] - 200; k < bb[2] + 50; k += 9) hd += `M${f1(k)} ${f1(bb[3])}L${f1(k + (bb[3] - bb[1]))} ${f1(bb[1])}`;
    o.push(path(poly(g.L) + poly(g.R) + poly(g.top), { fill: "rgba(251,248,242,.55)", stroke: T.ctl, sw: 1.5, dash: "5 4" }));
    o.push(path(hd, { stroke: T.ctl, sw: 1, clip: clipId, op: 0.5 }));
    const c: Pt = [(g.top[0][0] + g.top[2][0]) / 2, (g.top[0][1] + g.top[2][1]) / 2];
    o.push(text(c[0], c[1] + 6, "—", { anchor: "middle", fs: 18, fill: T.muted }));
    return o.join("");
  }
  if (g.kind === "cyl") {
    const body = poly(g.faces[0]);
    o.push(path(body, { fill: pt.tone === "esp" ? T.esp : T.sand, stroke: st, sw }));
    if (pt.rings) {
      let rd = "";
      for (let r = 1; r < pt.rings; r++) {
        const yy = g.c1[1] + ((g.c0[1] - g.c1[1]) * r) / pt.rings;
        rd += `M${f1(g.c0[0] - g.rx)} ${f1(yy)}A${f1(g.rx)} ${f1(g.ry)} 0 0 0 ${f1(g.c0[0] + g.rx)} ${f1(yy)}`;
      }
      o.push(path(rd, { stroke: T.ctl, sw: 1 }));
    }
    o.push(path(ellPath(g.c1[0], g.c1[1], g.rx, g.ry), { fill: pt.open ? T.esp : T.paper, stroke: st, sw }));
    if (pt.lens) {
      o.push(path(ellPath(g.c1[0], g.c1[1], g.rx * 0.62, g.ry * 0.62), { fill: T.esp, stroke: st, sw: 1 }));
      o.push(path(ellPath(g.c1[0] - g.rx * 0.18, g.c1[1] - g.ry * 0.2, g.rx * 0.14, g.ry * 0.14), { fill: T.peach }));
    }
    if (focus) o.push(path(body + ellPath(g.c1[0], g.c1[1], g.rx, g.ry), { fill: T.tint }));
    return o.join("");
  }
  const dark = pt.tone === "esp", tone = dark ? ["#4a3b31", "#3a2e26", "#2e241e"] : [T.paper, T.sand, T.line];
  o.push(path(poly(g.L), { fill: tone[1], stroke: st, sw }));
  o.push(path(poly(g.R), { fill: tone[2], stroke: st, sw }));
  o.push(path(poly(g.top), { fill: tone[0], stroke: st, sw }));
  let sd = "";
  if (pt.sx) for (let i = 1; i < pt.sx; i++) {
    const A = lerp(g.L[0], g.L[1], i / pt.sx), B = lerp(g.L[3], g.L[2], i / pt.sx);
    sd += `M${f1(A[0])} ${f1(A[1] + 1)}L${f1(B[0])} ${f1(B[1] - 1)}`;
  }
  if (pt.sz) for (let i = 1; i < pt.sz; i++) {
    const t = i / pt.sz, a1 = lerp(g.L[0], g.L[3], t), a2 = lerp(g.L[1], g.L[2], t), a3 = lerp(g.R[0], g.R[3], t);
    sd += `M${f1(a1[0])} ${f1(a1[1])}L${f1(a2[0])} ${f1(a2[1])}L${f1(a3[0])} ${f1(a3[1])}`;
  }
  if (pt.tx) for (let i = 1; i < pt.tx; i++) {
    const C = lerp(g.top[0], g.top[1], i / pt.tx), D = lerp(g.top[3], g.top[2], i / pt.tx);
    sd += `M${f1(C[0])} ${f1(C[1])}L${f1(D[0])} ${f1(D[1])}`;
  }
  if (pt.ty) for (let i = 1; i < pt.ty; i++) {
    const E = lerp(g.top[0], g.top[3], i / pt.ty), F = lerp(g.top[1], g.top[2], i / pt.ty);
    sd += `M${f1(E[0])} ${f1(E[1])}L${f1(F[0])} ${f1(F[1])}`;
  }
  if (sd) o.push(path(sd, { stroke: dark ? "#6b5a4c" : focus ? T.rust : T.ctl, sw: 1, op: focus && !dark ? 0.6 : 1 }));
  if (pt.slots) {
    let s = "";
    for (let i = 0; i < pt.slots; i++) {
      const u = (i + 0.6) / (pt.slots + 0.2);
      const P1 = lerp(lerp(g.R[0], g.R[1], u), lerp(g.R[3], g.R[2], u), 0.35);
      const P2 = lerp(lerp(g.R[0], g.R[1], u), lerp(g.R[3], g.R[2], u), 0.65);
      s += `M${f1(P1[0])} ${f1(P1[1])}L${f1(P2[0])} ${f1(P2[1])}`;
    }
    o.push(path(s, { stroke: dark ? T.peach : T.ink, sw: 2 }));
  }
  if (!dark) o.push(path("M" + [g.L[0], g.L[1], g.R[0]].map((q) => f1(q[0]) + " " + f1(q[1] - 1.3)).join("L"), { stroke: T.hi, sw: 1 }));
  if (focus) o.push(path(poly(g.L) + poly(g.R) + poly(g.top), { fill: T.tint }));
  return o.join("");
}

type Leader = { pt: Part; a: Pt; ly: number };

/** Build the model at an explode factor. Pure and deterministic. */
export function model(spec: ModelSpec, opt: ModelOptions = {}): ModelResult {
  const t = opt.t || 0, focusId = opt.focus || spec.focus, labels = opt.labels !== false, prefix = opt.idPrefix || "m";
  const parts = spec.parts.map((pt) => ({ ...pt, y: pt.y + (pt.dy || 0) * t, z: pt.z + (pt.lift || 0) * t }));
  const G: Record<string, Geom> = {};
  for (const pt of parts) G[pt.id] = geom(pt, pt.z);
  let bb: BBox = [1e9, 1e9, -1e9, -1e9];
  for (const pt of parts) bb = union(bb, G[pt.id].bbox);

  const Ls: Leader[] = [], Rs: Leader[] = [];
  for (const pt of parts) {
    if (!pt.label || (opt.only && pt.id !== opt.only)) continue;
    const g = G[pt.id];
    (g.side === "left" ? Ls : Rs).push({ pt, a: g.anchor, ly: 0 });
  }
  const LH = 44, segs: { id: string; pts: Pt[] }[] = [], out: string[] = [], lbls: string[] = [];
  let bb2: BBox = [...bb], fbox: BBox | null = null;
  const lay = (list: Leader[], dir: 1 | -1) => {
    list.sort((m, n) => m.a[1] - n.a[1]);
    let y = -1e9;
    for (const m of list) {
      m.ly = Math.max(m.a[1], y + LH);
      y = m.ly;
    }
    const N = list.length, ob = opt.only && G[opt.only] ? G[opt.only].bbox : bb, base = dir > 0 ? ob[2] + 16 : ob[0] - 16;
    list.forEach((m, k) => {
      const ex = base + dir * 7 * (N - 1 - k), lx = base + dir * 7 * N + dir * 8, focus = m.pt.id === focusId;
      const pts: Pt[] = [m.a, [ex, m.a[1]], [ex, m.ly], [lx, m.ly]];
      segs.push({ id: m.pt.id, pts });
      const ghost = m.pt.kind === "ghost", col = focus ? T.rust : ghost ? T.ctl : T.muted;
      out.push(path("M" + pts.map((q) => f1(q[0]) + " " + f1(q[1])).join("L"), { stroke: col, sw: focus ? 1.75 : 1.25, dash: ghost ? "4 3" : null }));
      out.push(path(ellPath(m.a[0], m.a[1], 3, 3), { fill: col }));
      const tx = lx + dir * 6, anchor = dir > 0 ? "start" : "end";
      const l1 = (m.pt.tag ? m.pt.tag + "  " : "") + (m.pt.label || "");
      const l2 = ghost ? "— · source: " + (m.pt.source || "not in repo") : m.pt.note || "";
      lbls.push(
        `<g class="lbl${focus ? " f" : ""}" data-label="${esc(m.pt.id)}">` +
          text(tx, m.ly + 5, l1, { fs: LABEL_FS, fw: 500, anchor, fill: focus ? T.rust : T.ink }) +
          (l2 ? text(tx, m.ly + 24, l2, { fs: LABEL_FS, anchor, fill: T.muted, ff: SANS }) : "") +
          "</g>",
      );
      const w1 = Math.max(l1.length * 8.6, l2.length * 7.6);
      const x0 = dir > 0 ? tx : tx - w1, x1 = dir > 0 ? tx + w1 : tx;
      bb2 = [Math.min(bb2[0], x0), Math.min(bb2[1], m.ly - 14), Math.max(bb2[2], x1), Math.max(bb2[3], m.ly + 30)];
      if (focus) {
        let fb: BBox = [...G[m.pt.id].bbox];
        if (m.pt.id === spec.focus) for (const id of spec.focusGroup || []) if (G[id]) fb = union(fb, G[id].bbox);
        fbox = [Math.min(m.a[0], x0, fb[0]), Math.min(m.ly - 16, fb[1]), Math.max(m.a[0], x1, fb[2]), Math.max(m.ly + 32, fb[3])];
      }
    });
  };
  if (labels) {
    lay(Rs, 1);
    lay(Ls, -1);
  }

  // Crossing check: sample every leader every 2 units against every other part's faces.
  let crossings = 0;
  for (const s of segs) {
    for (let i = 0; i < s.pts.length - 1; i++) {
      const A = s.pts[i], B = s.pts[i + 1], len = Math.hypot(B[0] - A[0], B[1] - A[1]);
      for (let d = i === 0 ? 4 : 0; d <= len; d += 2) {
        const q: Pt = [A[0] + ((B[0] - A[0]) * d) / len, A[1] + ((B[1] - A[1]) * d) / len];
        for (const pt of parts) {
          if (pt.id === s.id && i === 0) continue;
          if (G[pt.id].faces.some((f) => inPoly(q, f))) crossings++;
        }
      }
    }
  }

  const pad = 14, W = bb2[2] - bb2[0] + pad * 2, H = bb2[3] - bb2[1] + pad * 2, defs: string[] = [], body: string[] = [];
  parts.forEach((pt, n) => {
    const g = G[pt.id], cs = iso(pt.x + pt.a / 2, pt.y + pt.b / 2, 0);
    if (pt.z <= 0.01) body.push(path(ellPath(cs[0] + 6, cs[1] + 4, (pt.a + pt.b) * 0.5, (pt.a + pt.b) * 0.2), { fill: T.contact }));
    body.push(
      `<g class="part${pt.id === focusId ? " focus" : ""}" data-part="${esc(pt.id)}">` +
        drawPart(g, pt, pt.id === focusId, defs, `${prefix}-h${n}`) +
        "</g>",
    );
  });
  return {
    W,
    H,
    vb: [bb2[0] - pad, bb2[1] - pad, W, H],
    crossings,
    fbox,
    inner: (defs.length ? `<defs>${defs.join("")}</defs>` : "") + body.join("") + `<g class="leaders">${out.join("")}</g>` + lbls.join(""),
  };
}

export function modelSvg(spec: ModelSpec, opt: ModelOptions = {}, cls = "", scale = 1) {
  const m = model(spec, opt);
  const html =
    `<svg xmlns="http://www.w3.org/2000/svg" class="model ${cls}" viewBox="${m.vb.map(f1).join(" ")}" width="${f1(m.W * scale)}" height="${f1(m.H * scale)}" role="img" aria-label="${esc(spec.alt)}" data-cross="${m.crossings}">` +
    m.inner +
    "</svg>";
  return { m, html };
}

/** Phone detail crop of the focus part at `scale` (2 = twice the overview scale), capped to maxW. */
export function cropSvg(spec: ModelSpec, opt: ModelOptions, scale: number, maxW: number) {
  const m = model(spec, opt), f = m.fbox || [m.vb[0], m.vb[1], m.vb[0] + m.W, m.vb[1] + m.H];
  const pad = 10, w = f[2] - f[0] + pad * 2, h = f[3] - f[1] + pad * 2, k = Math.min(scale, maxW / w);
  return {
    m,
    scale: k,
    html:
      `<svg xmlns="http://www.w3.org/2000/svg" class="model crop" viewBox="${[f[0] - pad, f[1] - pad, w, h].map(f1).join(" ")}" width="${f1(w * k)}" height="${f1(h * k)}" role="img" aria-label="Detail A at 2:1: ${esc(spec.focusName)}" data-cross="${m.crossings}" data-scale="${f1(k * 100) / 100}">` +
      m.inner +
      "</svg>",
  };
}

/** Drawing title block (DWG / REV / SCALE / STATUS). */
export function titleblock(o: { dwg: string; rev?: string; scale?: string; status?: string; w?: number }) {
  const w = o.w || 380;
  const cells: [string, string][] = [["DWG", o.dwg], ["REV", o.rev || "A"], ["SCALE", o.scale || "NTS"], ["STATUS", o.status || "DRAFT"]];
  const cw = [0.34, 0.14, 0.2, 0.32];
  let xx = 0, dv = "", body = path(`M0.75 0.75h${w - 1.5}v44.5h${-(w - 1.5)}Z`, { fill: T.paper, stroke: T.ink, sw: 1.5 });
  cells.forEach(([k, v], i) => {
    if (i) dv += `M${f1(xx)} 0.75V45.25`;
    body += text(xx + 8, 16, k, { fs: 12, fill: T.muted, ls: 0.8 }) + text(xx + 8, 36, v, { fs: 13, fw: 500 });
    xx += cw[i] * w;
  });
  body += path(dv, { stroke: T.ink, sw: 1 });
  // Rendered at 1.1x so the 12-unit cell names land at 13 px or more.
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} 46" width="${f1(w * 1.1)}" height="${f1(46 * 1.1)}" role="img" aria-label="Title block ${cells.map((c) => c.join(" ")).join(", ")}">${body}</svg>`;
}

export type EvidenceKind = "code" | "doc" | "run" | "conflict" | "unknown";

/** Small line swatch for how a number is known. */
export function evidenceSwatch(kind: EvidenceKind) {
  const y = 12;
  let b = "";
  if (kind === "code") b = path(`M0 ${y}h64`, { stroke: T.ink, sw: 1.5 });
  if (kind === "run") b = path(`M0 ${y}h64`, { stroke: T.ink, sw: 1.5, dash: "6 4" });
  if (kind === "doc") b = path(`M0 ${y}h64`, { stroke: T.ink, sw: 1.5, dash: "1.5 3.5" });
  if (kind === "conflict") b = path(`M0 ${y - 2}h64M0 ${y + 2}h64`, { stroke: T.ink, sw: 1 });
  if (kind === "unknown") {
    let hd = "";
    for (let i = -14; i < 70; i += 8) hd += `M${i} 19L${i + 14} 5`;
    b =
      `<defs><clipPath id="ev-${kind}"><path d="M0 5h64v14h-64Z"/></clipPath></defs>` +
      path("M0 5h64v14h-64Z", { stroke: T.ctl, sw: 1, dash: "4 3" }) +
      path(hd, { stroke: T.ctl, sw: 1, clip: `ev-${kind}` });
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 24" width="64" height="24" aria-hidden="true">${b}</svg>`;
}

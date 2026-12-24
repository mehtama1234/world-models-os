"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { MODEL } from "./content";
import { cropSvg, model, modelSvg, titleblock } from "./model";

export const NAV = [
  { href: "/bench", label: "Home" },
  { href: "/bench/how", label: "How it works" },
  { href: "/bench/evidence", label: "Evidence" },
  { href: "/bench/picking", label: "Picking cell" },
  { href: "/bench/deck", label: "Deck" },
];

/** Renders "Plain text *italic accent*" as text with an <em>. */
export function Accent({ text }: { text: string }) {
  const bits = text.split("*");
  return (
    <>
      {bits.map((b, i) => (i % 2 ? <em key={i}>{b}</em> : <Fragment key={i}>{b}</Fragment>))}
    </>
  );
}

export function useReducedMotion() {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!mq) return;
    setReduced(mq.matches);
    const on = () => setReduced(mq.matches);
    mq.addEventListener?.("change", on);
    return () => mq.removeEventListener?.("change", on);
  }, []);
  return reduced;
}

export function Chrome({ children }: { children: React.ReactNode }) {
  const current = usePathname();
  const [open, setOpen] = useState(false);
  useEffect(() => setOpen(false), [current]);
  return (
    <div className="bench" data-testid="bench-root">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <header className="hd dk">
        <div className="wrap">
          <Link className="brand" href="/bench">
            WORLDOS
          </Link>
          <button
            className="menu-btn"
            type="button"
            aria-expanded={open}
            aria-controls="bench-nav"
            onClick={() => setOpen((v) => !v)}
          >
            {open ? "Close" : "Menu"}
          </button>
          <nav aria-label="Primary">
            <ul className={"nav" + (open ? " open" : "")} id="bench-nav">
              {NAV.map((n) => (
                <li key={n.href}>
                  <Link href={n.href} aria-current={current === n.href ? "page" : undefined}>
                    {n.label}
                  </Link>
                </li>
              ))}
              <li>
                <Link href="/picking" className="cta" prefetch={false}>
                  Workspace
                </Link>
              </li>
            </ul>
          </nav>
        </div>
      </header>
      {/* The cockpit layout already provides the <main> landmark around this page. */}
      <div id="main" tabIndex={-1}>
        {children}
      </div>
      <footer className="ft dk">
        <div className="wrap">
          <div>
            <p className="eyebrow">WorldOS · release bench</p>
            <p style={{ margin: "8px 0 0", maxWidth: "52ch" }}>
              Decide whether a robot policy is ready for a specific job, and choose the smallest physical experiment
              that could change that decision.
            </p>
            <p className="mono" style={{ margin: "8px 0 0", fontSize: 13 }}>
              File and line references were checked at commit 86b3172.
            </p>
          </div>
          <nav aria-label="Footer">
            <ul>
              {NAV.map((n) => (
                <li key={n.href}>
                  <Link href={n.href}>{n.label}</Link>
                </li>
              ))}
              <li>
                <Link href="/picking" prefetch={false}>
                  Workspace
                </Link>
              </li>
            </ul>
          </nav>
        </div>
      </footer>
    </div>
  );
}

export function TitleBlock({ dwg, status = "MODELLED", w = 380 }: { dwg: string; status?: string; w?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const [avail, setAvail] = useState<number>();
  useEffect(() => {
    const el = ref.current?.parentElement;
    if (!el) return;
    const ro = new ResizeObserver(() => setAvail(el.getBoundingClientRect().width));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const width = Math.max(280, Math.min(w, avail ? avail / 1.1 : w));
  return <div ref={ref} className="tb" dangerouslySetInnerHTML={{ __html: titleblock({ dwg, status, w: width }) }} />;
}

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, width] as const;
}

/**
 * The 2.5D model figure. Desktop: full model with leaders, scaled so labels stay >= 13 px.
 * Phone (< 700 px): label-free overview plus a 2:1 detail crop of the focus part.
 */
export function ModelFigure({
  id,
  exploded,
  focus = MODEL.focus,
  fitHeight = false,
  detailCaption,
  children,
  style,
}: {
  id: string;
  exploded: boolean;
  focus?: string;
  fitHeight?: boolean;
  detailCaption: string;
  children?: React.ReactNode;
  style?: React.CSSProperties;
}) {
  const reduced = useReducedMotion();
  const [t, setT] = useState(exploded ? 1 : 0);
  const tRef = useRef(t);
  tRef.current = t;
  useEffect(() => {
    const to = exploded ? 1 : 0, from = tRef.current;
    if (from === to) return;
    if (reduced) {
      setT(to);
      return;
    }
    let raf = 0;
    const t0 = performance.now();
    const step = (now: number) => {
      const k = Math.min(1, (now - t0) / 600), e = 1 - Math.pow(1 - k, 3);
      setT(from + (to - from) * e);
      if (k < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [exploded, reduced]);

  const [deskRef, deskW] = useWidth<HTMLDivElement>();
  const [mobRef, mobW] = useWidth<HTMLDivElement>();
  const [viewH, setViewH] = useState(0);
  useEffect(() => {
    if (!fitHeight) return;
    const on = () => setViewH(window.innerHeight);
    on();
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, [fitHeight]);

  const desk = useMemo(() => {
    const r = modelSvg(MODEL, { t, focus, idPrefix: id + "-d" });
    let k = 1;
    if (deskW) {
      const m1 = model(MODEL, { t: 1, focus }), WW = Math.max(r.m.W, m1.W), HH = Math.max(r.m.H, m1.H);
      const maxH = fitHeight && viewH ? Math.max(300, viewH - 64 - 40 - 170) / HH : 1.5;
      // 0.93 keeps the 14-unit labels at 13 px or more.
      k = Math.max(0.93, Math.min(deskW / WW, maxH, 1.5));
    }
    return { ...modelSvg(MODEL, { t, focus, idPrefix: id + "-d" }, "", k), k };
  }, [t, focus, deskW, viewH, fitHeight, id]);

  const mob = useMemo(() => {
    const ov = modelSvg(MODEL, { t, focus, labels: false, idPrefix: id + "-o" });
    const mw = mobW || 326, ovScale = Math.min(1, mw / ov.m.W);
    const ovHtml = modelSvg(MODEL, { t, focus, labels: false, idPrefix: id + "-o" }, "overview").html;
    const crop = cropSvg(MODEL, { t, focus, only: focus, idPrefix: id + "-c" }, ovScale * 2, mw - 4);
    return { ov: ovHtml, crop };
  }, [t, focus, mobW, id]);

  return (
    <figure className="fig" id={id} data-cross={desk.m.crossings} data-testid="bench-model" style={{ margin: 0, ...style }}>
      <div className="fig-desk" ref={deskRef} data-scale={desk.k.toFixed(3)} dangerouslySetInnerHTML={{ __html: desk.html }} />
      <div className="fig-mob" ref={mobRef}>
        <div className="ov" dangerouslySetInnerHTML={{ __html: mob.ov }} />
        <p className="cap" style={{ margin: "8px 0 0" }}>
          {detailCaption}
        </p>
        <div className="dt" data-scale={mob.crop.scale.toFixed(3)} dangerouslySetInnerHTML={{ __html: mob.crop.html }} />
      </div>
      {children}
    </figure>
  );
}

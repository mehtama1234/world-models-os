"use client";

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { MODEL } from "../content";
import { modelSvg, titleblock } from "../model";
import { Accent } from "../ui";

type Item = { big: string; label: string; code: string };
type Slide = {
  title: string;
  dark?: boolean;
  eyebrow: string;
  h2: string;
  cap?: string;
  model?: boolean;
  steps?: string[];
  nums?: Item[];
  ghosts?: Item[];
};

const SLIDES: Slide[] = [
  {
    title: "Title",
    dark: true,
    eyebrow: "WorldOS · deck",
    h2: "Ready for this job? *Run the smallest trial that could say no.*",
    model: true,
    cap: "FIG. D1 — The release bench, assembled. Rust: the picking cell.",
  },
  {
    title: "How",
    eyebrow: "How it works",
    h2: "Freeze, pick, decide. *Unresolved means HOLD.*",
    steps: [
      "Freeze a forecast before any trial runs.",
      "Pick the next matched pair to run.",
      "Decide HOLD or RELEASE from finite bounds.",
    ],
  },
  {
    title: "Proof",
    eyebrow: "Proof · re-run here",
    h2: "The replay reproduces. *The digests match.*",
    nums: [
      { big: "53", label: "matched sessions replayed", code: "README.md:5" },
      { big: "4/6 · 14", label: "settled · pairs, WorldOS order", code: "PICKING-REPLAY.md:53" },
      { big: "295", label: "source pins verified", code: "re-run 2026-12-12" },
    ],
  },
  {
    title: "What is not proven",
    eyebrow: "What is not proven",
    h2: "No hours saved yet. *No miss tolerance agreed.*",
    ghosts: [
      { big: "—", label: "Cycle-hour savings", code: "source: pilot timing" },
      { big: "—", label: "Miss tolerance", code: "source: partner protocol" },
      { big: "—", label: "Meaning review", code: "source: a person" },
    ],
    cap: "FIG. D4 — Ghosts: dashed and hatched until measured.",
  },
  {
    title: "Where the docs disagree",
    dark: true,
    eyebrow: "Honesty",
    h2: "Four doc claims corrected. *None still open.*",
    nums: [
      { big: "4", label: "doc claims corrected", code: "README.md · PAIRED-PROMOTION:33 · AGENTS.md" },
      { big: "1.42", label: "effective sites, doc and engine", code: "field_support.py:73" },
      { big: "planned", label: "packet tooling in the agent guide", code: "AGENTS.md:35" },
    ],
  },
];

const pad2 = (n: number) => String(n).padStart(2, "0");
const plain = (s: string) => s.replace(/\*/g, "");

/** Text version of a slide, shown under the stage on phones. */
function notes(s: Slide): string[] {
  if (s.steps) return s.steps;
  return (s.nums || s.ghosts || []).map((x) => (x.big === "—" ? `${x.label} · ${x.code}` : `${x.big} · ${x.label} · ${x.code}`));
}

export default function BenchDeck() {
  const [i, setI] = useState(0);
  const [full, setFull] = useState(false);
  const [rot, setRot] = useState(false);
  const shell = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const n = SLIDES.length;
  const art = useMemo(() => modelSvg(MODEL, { labels: false, t: 0, idPrefix: "deck" }).html, []);

  useEffect(() => {
    const k = parseInt(window.location.hash.slice(2), 10);
    if (k >= 1 && k <= n) setI(k - 1);
  }, [n]);

  const go = useCallback(
    (k: number) => {
      const next = Math.max(0, Math.min(n - 1, k));
      setI(next);
      history.replaceState(null, "", "#s" + (next + 1));
    },
    [n],
  );

  const fit = useCallback(() => {
    const b = box.current, st = stage.current;
    if (!b || !st) return;
    const r = full && innerHeight > innerWidth;
    setRot(r);
    const W = r ? innerHeight : full ? innerWidth : b.clientWidth;
    const H = r ? innerWidth - 60 : full ? innerHeight - 140 : Math.max(200, innerHeight - 64 - 76 - 24);
    const s = Math.min(W / 960, H / 540);
    b.style.height = (540 * s).toFixed(1) + "px";
    b.style.width = full ? (960 * s).toFixed(1) + "px" : "";
    st.style.transform = `scale(${s})`;
    st.style.left = full ? "0px" : ((b.clientWidth - 960 * s) / 2).toFixed(1) + "px";
    b.dataset.scale = s.toFixed(4);
  }, [full]);

  useLayoutEffect(() => {
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, [fit]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName || "";
      if (/INPUT|TEXTAREA|SELECT/.test(tag)) return;
      if (e.key === "ArrowRight" || e.key === "PageDown") {
        go(i + 1);
        e.preventDefault();
      }
      if (e.key === "ArrowLeft" || e.key === "PageUp") {
        go(i - 1);
        e.preventDefault();
      }
      if (e.key === "Escape" && full) setFull(false);
    };
    const onFs = () => {
      if (!document.fullscreenElement && full && !rot) setFull(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("fullscreenchange", onFs);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("fullscreenchange", onFs);
    };
  }, [go, i, full, rot]);

  function toggleFull() {
    if (full) {
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      setFull(false);
      return;
    }
    const el = shell.current;
    const req = el?.requestFullscreen ? el.requestFullscreen() : Promise.reject(new Error("no fullscreen"));
    req.then(
      () => {
        const o = screen.orientation as ScreenOrientation & { lock?: (o: string) => Promise<void> };
        o?.lock?.("landscape").catch(() => {});
        setFull(true);
      },
      () => setFull(true),
    );
  }

  const cur = SLIDES[i];
  return (
    <>
      <h1 className="sr">WorldOS deck</h1>
      <div
        ref={shell}
        className={"deck-shell" + (full ? " full" : "") + (rot ? " rot" : "")}
        aria-label="Deck. Use the left and right arrow keys."
        data-testid="bench-deck"
      >
        <div className="wrap" style={{ paddingTop: 0 }}>
          <div className="stage-box" ref={box}>
            <div className="stage" ref={stage}>
              {SLIDES.map((s, k) => (
                <section
                  key={s.title}
                  className={"slide " + (s.dark ? "dkS" : "ltS") + (k === i ? " on" : "")}
                  data-title={s.title}
                  aria-roledescription="slide"
                  aria-label={`${k + 1} of ${n}: ${s.title}`}
                  aria-hidden={k !== i}
                >
                  <p className="eyebrow">{s.eyebrow}</p>
                  <h2>
                    <Accent text={s.h2} />
                  </h2>
                  {s.model && (
                    <div
                      className="art"
                      style={{ background: "#fbf8f2", borderRadius: 6, padding: "8px 16px", alignSelf: "flex-start" }}
                      dangerouslySetInnerHTML={{ __html: art }}
                    />
                  )}
                  {s.steps && (
                    <ol className="big">
                      {s.steps.map((t, j) => (
                        <li key={t}>
                          <b>{j + 1}</b>
                          {t}
                        </li>
                      ))}
                    </ol>
                  )}
                  {s.nums && (
                    <div className="nums">
                      {s.nums.map((x) => (
                        <div key={x.label}>
                          <b>{x.big}</b>
                          <span>{x.label}</span>
                          <code>{x.code}</code>
                        </div>
                      ))}
                    </div>
                  )}
                  {s.ghosts && (
                    <div className="ghosts">
                      {s.ghosts.map((x) => (
                        <div className="g" key={x.label}>
                          <b>{x.big}</b>
                          <span>{x.label}</span>
                          <code>{x.code}</code>
                        </div>
                      ))}
                    </div>
                  )}
                  <div className="sfoot">
                    <span className="mono" style={{ fontSize: 18 }}>
                      {pad2(k + 1)} / {pad2(n)}
                    </span>
                    {s.cap && (
                      <p className="cap" style={{ margin: 0, maxWidth: "40ch" }}>
                        {s.cap}
                      </p>
                    )}
                    <div
                      className="tb"
                      dangerouslySetInnerHTML={{ __html: titleblock({ dwg: "WM-D" + pad2(k + 1), status: "PROPOSED", w: 340 }) }}
                    />
                  </div>
                </section>
              ))}
            </div>
          </div>
          <div className="deck-bar">
            <button className="cta" type="button" onClick={() => go(i - 1)}>
              ← Previous
            </button>
            <div className="dots">
              {SLIDES.map((s, k) => (
                <button
                  key={s.title}
                  className="dot"
                  type="button"
                  aria-label={`Slide ${k + 1}: ${s.title}`}
                  aria-current={k === i}
                  onClick={() => go(k)}
                >
                  {k + 1}
                </button>
              ))}
            </div>
            <span className="mono" aria-live="polite" style={{ fontSize: 13, minWidth: 56, textAlign: "center" }} data-testid="deck-count">
              {i + 1} / {n}
            </span>
            <button className="cta" type="button" onClick={() => go(i + 1)}>
              Next →
            </button>
          </div>
          <div className="deck-tools">
            <button className="cta ghost" type="button" aria-pressed={full} onClick={toggleFull}>
              {full ? "Exit full screen" : "Full screen"}
            </button>
          </div>
          <section className="dnotes" aria-live="polite" aria-label="Slide text" data-testid="deck-notes">
            <p className="eyebrow">
              Slide {i + 1} of {n} · {cur.eyebrow}
            </p>
            <h2>{plain(cur.h2)}</h2>
            {notes(cur).length > 0 && (
              <ol>
                {notes(cur).map((t) => (
                  <li key={t}>{t}</li>
                ))}
              </ol>
            )}
            {cur.cap && <p className="cap">{cur.cap}</p>}
          </section>
          <p className="cap" style={{ color: "#ece4d5", margin: "10px 0 0", textAlign: "center" }}>
            Arrow keys move between slides. Slides stay 16:9 at every width.
          </p>
        </div>
      </div>
    </>
  );
}

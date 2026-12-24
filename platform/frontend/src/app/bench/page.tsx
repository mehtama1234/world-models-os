"use client";

import Link from "next/link";
import { useState } from "react";
import { Accent, ModelFigure, TitleBlock } from "./ui";

const GHOSTS = [
  {
    tag: "hours",
    name: "Measured cycle and reset hours",
    why: "The 30% physical-hours reduction is a default target; the replay says it “remains unverified”.",
    needs: "vision/PICKING-REPLAY.md:94 → pilot timing records",
  },
  {
    tag: "tolerance",
    name: "Agreed miss tolerance",
    why: "How many missed failures a job can accept has to be frozen with the partner first.",
    needs: "a frozen pilot protocol",
  },
  {
    tag: "review",
    name: "Meaning review of the claims",
    why: "Every vision document stays draft; no claim is allowed until a person reviews it.",
    needs: "a reviewer’s Accept / Revise / Reject",
  },
];

const ALWAYS = [
  ["Always · 01", "The forecast is frozen *before the trial runs.*"],
  ["Always · 02", "An unresolved case *defaults to HOLD.*"],
  ["Always · 03", "A passing check *is not physical safety.*"],
];

export default function BenchHome() {
  const [exploded, setExploded] = useState(false);
  return (
    <>
      <section className="dk hero">
        <div className="wrap hero-grid">
          <div>
            <p className="eyebrow">Sheet 01 · the release bench</p>
            <h1>
              <Accent text="Is the policy ready for this job? *Run the smallest trial that could say no.*" />
            </h1>
            <p className="lead">
              WorldOS freezes a forecast before any hardware runs, picks the next matched trial, records what happened
              and returns HOLD or RELEASE from finite worst-case bounds.
            </p>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 12, marginTop: 20, alignItems: "center" }}>
              <button
                className="toggle"
                id="explode"
                type="button"
                aria-pressed={exploded}
                aria-controls="hero-fig"
                onClick={() => setExploded((v) => !v)}
              >
                [ view : {exploded ? "exploded" : "assembled"} ]
              </button>
              <Link className="cta ghost" href="/bench/how">
                How it works
              </Link>
            </div>
            <p className="sr" aria-live="polite">
              {exploded ? "Exploded: each layer lifted apart so every part shows." : "Assembled."}
            </p>
          </div>
          <ModelFigure
            id="hero-fig"
            exploded={exploded}
            fitHeight
            detailCaption="DETAIL A · 2:1 — the picking cell, the focus part, at twice the overview scale."
          >
            <div className="figfoot">
              <p className="cap" style={{ maxWidth: "60ch" }}>
                FIG. 1 — The bench as the code wires it. Generic; not to scale. Hatched: not measured. Rust: the picking
                cell.
              </p>
              <TitleBlock dwg="WM-01 MODEL" />
            </div>
          </ModelFigure>
        </div>
      </section>
      <section className="sec">
        <div className="wrap">
          <p className="eyebrow">Sheet 02 · what the repo cannot show yet</p>
          <h2 style={{ margin: "12px 0 28px", maxWidth: "28ch" }}>
            <Accent text="The hours saved are not measured. *So they are drawn, not claimed.*" />
          </h2>
          <div className="grid g3">
            {GHOSTS.map((g) => (
              <article key={g.tag} className="card ghostcard" data-ghost={g.tag}>
                <p className="eyebrow">Unknown · {g.tag}</p>
                <h3>{g.name}</h3>
                <p>
                  <span className="mono" style={{ fontSize: 20 }}>
                    —
                  </span>{" "}
                  {g.why}
                </p>
                <p className="src">ghost tag · needs: {g.needs}</p>
              </article>
            ))}
          </div>
          <p style={{ marginTop: 20 }}>
            <Link href="/bench/evidence">See every number and its source</Link>
          </p>
        </div>
      </section>
      <section className="dk sec">
        <div className="wrap grid g3">
          {ALWAYS.map(([k, v]) => (
            <div key={k}>
              <p className="eyebrow">{k}</p>
              <p className="always">
                <Accent text={v} />
              </p>
            </div>
          ))}
        </div>
      </section>
    </>
  );
}

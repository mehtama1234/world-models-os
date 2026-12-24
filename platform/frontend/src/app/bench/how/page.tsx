"use client";

import { useState } from "react";
import { STEPS } from "../content";
import { Accent, ModelFigure, TitleBlock } from "../ui";

export default function BenchHow() {
  const [open, setOpen] = useState<number | null>(null);
  const focusStep = STEPS[open ?? 0];
  return (
    <section className="sec" style={{ paddingTop: 36 }}>
      <div className="wrap">
        <p className="eyebrow">Sheet 03 · how it works</p>
        <h1 style={{ marginTop: 10, maxWidth: "24ch" }}>
          <Accent text="Six steps from archive to decision. *Unresolved means HOLD.*" />
        </h1>
        <p className="lead">Open a step to see what it does and which file does it. The part it uses turns rust on the model.</p>
        <div className="grid how-grid" style={{ marginTop: 28, alignItems: "start" }}>
          <ol className="steps">
            {STEPS.map((s, i) => {
              const isOpen = open === i;
              return (
                <li key={s.title} className={isOpen ? "on" : undefined}>
                  <button
                    className="step-btn"
                    type="button"
                    aria-expanded={isOpen}
                    aria-controls={"sb" + (i + 1)}
                    onClick={() => setOpen(isOpen ? null : i)}
                  >
                    <span className="k">{String(i + 1).padStart(2, "0")}</span>
                    <span>{s.title}</span>
                  </button>
                  <div className="step-body" id={"sb" + (i + 1)} hidden={!isOpen}>
                    <p>{s.body}</p>
                    <p className="mono">Code: {s.src}</p>
                    <p className="mono">On the model: {s.partName}</p>
                  </div>
                </li>
              );
            })}
          </ol>
          <ModelFigure
            id="how-fig"
            exploded
            focus={focusStep.part}
            detailCaption="DETAIL A · 2:1 — the part for the open step."
            style={{ boxShadow: "none", border: "1px solid #dccfba" }}
          >
            <div className="figfoot">
              <p className="cap">
                FIG. 2 — The model, exploded, with the open step&apos;s part in rust. Rust:{" "}
                <span data-testid="how-focus-part">{focusStep.partName}</span>.
              </p>
              <TitleBlock dwg="WM-02 FLOW" />
            </div>
          </ModelFigure>
        </div>
      </div>
    </section>
  );
}

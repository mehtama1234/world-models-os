"use client";

import { useEffect, useRef, useState } from "react";
import { CLAIMS, CORRECTED } from "../content";
import { evidenceSwatch, type EvidenceKind } from "../model";
import { Accent, TitleBlock } from "../ui";

const KINDS: [EvidenceKind, string][] = [
  ["code", "In the code"],
  ["doc", "Stated in docs"],
  ["run", "Re-run here"],
  ["conflict", "Conflict"],
  ["unknown", "Unknown"],
];
const KIND_LABEL = Object.fromEntries(KINDS) as Record<EvidenceKind, string>;

export default function BenchEvidence() {
  const [sel, setSel] = useState<string | null>(null);
  const ins = useRef<HTMLElement>(null);
  useEffect(() => {
    const c = new URLSearchParams(window.location.search).get("c");
    if (c && CLAIMS.some((x) => x.id === c)) setSel(c);
  }, []);
  const counts: Partial<Record<EvidenceKind, number>> = {};
  for (const c of CLAIMS) counts[c.kind] = (counts[c.kind] || 0) + 1;
  const max = Math.max(1, ...KINDS.map(([k]) => counts[k] || 0));
  const c = CLAIMS.find((x) => x.id === sel);
  return (
    <section className="sec" style={{ paddingTop: 36 }}>
      <div className="wrap">
        <p className="eyebrow">Sheet 04 · evidence</p>
        <h1 style={{ marginTop: 10, maxWidth: "26ch" }}>
          <Accent text="Every number, with its line. *None is still open; four doc claims were corrected.*" />
        </h1>
        <p className="lead">
          Pick a row to see the quote. Code constants are solid; numbers only in docs are dotted; numbers re-run here are
          dashed.
        </p>
        <div className="grid g2" style={{ marginTop: 28, alignItems: "start" }}>
          <div className="sheet" style={{ boxShadow: "none", border: "1px solid #dccfba" }}>
            <p className="eyebrow" style={{ marginBottom: 12 }}>
              Numbers by how we know them · counted from the table
            </p>
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {KINDS.map(([k, label]) => {
                const n = counts[k] || 0;
                return (
                  <div key={k} className={"evrow" + (k === "conflict" ? " f" : "")} data-kind={k}>
                    <span className="evk">{label}</span>
                    <span aria-hidden="true" dangerouslySetInnerHTML={{ __html: evidenceSwatch(k) }} />
                    <span className="evbar">
                      <span style={{ width: (n / max) * 100 + "%" }} className={k} />
                    </span>
                    <span className="evn num">{n}</span>
                  </div>
                );
              })}
            </div>
            <div className="figfoot">
              <p className="cap" style={{ maxWidth: "60ch" }}>
                FIG. 3 — Counts are computed from the rows below. Solid: in the code. Dotted: stated in docs. Dashed:
                re-run here. Double: conflict. Rust: conflicts.
              </p>
              <TitleBlock dwg="WM-03 CLAIMS" status="COMPUTED" w={340} />
            </div>
          </div>
          <aside id="ins" ref={ins} tabIndex={-1} aria-live="polite" className="notice ghostbox" style={{ display: "block" }}>
            {c ? (
              <>
                <p className="eyebrow">
                  {c.id} · {KIND_LABEL[c.kind]}
                </p>
                <p className="insv">{c.value}</p>
                <p style={{ margin: "4px 0 8px" }}>{c.claim}</p>
                <p className="mono" style={{ margin: 0, fontSize: 13 }}>
                  Source: {c.src}
                </p>
                {c.quote && <p className="quote">“{c.quote}”</p>}
                {c.note && <p style={{ margin: "8px 0 0", fontSize: 15 }}>{c.note}</p>}
              </>
            ) : (
              <p style={{ margin: 0 }}>Pick a row to see where the number comes from.</p>
            )}
          </aside>
        </div>
        <div className="tbl-wrap" style={{ marginTop: 28 }}>
          <table>
            <caption className="eyebrow" style={{ textAlign: "left", padding: 12 }}>
              Every number on this site, with its source file and line
            </caption>
            <thead>
              <tr>
                <th scope="col">ID</th>
                <th scope="col">Claim</th>
                <th scope="col">Value</th>
                <th scope="col">Source</th>
                <th scope="col">How we know</th>
              </tr>
            </thead>
            <tbody>
              {CLAIMS.map((x) => (
                <tr key={x.id} className={x.id === sel ? "sel" : undefined}>
                  <td className="mono">{x.id}</td>
                  <td>
                    <button
                      type="button"
                      className="rowbtn"
                      aria-pressed={x.id === sel}
                      onClick={() => {
                        setSel(x.id);
                        requestAnimationFrame(() => ins.current?.focus());
                      }}
                    >
                      {x.claim}
                    </button>
                  </td>
                  <td className="n">{x.value}</td>
                  <td className="mono src">{x.src}</td>
                  <td>
                    <span className={"kind k-" + x.kind}>{KIND_LABEL[x.kind].toLowerCase()}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <section aria-labelledby="bench-corrected-h" style={{ marginTop: 28 }} data-testid="bench-corrected">
          <h2 id="bench-corrected-h" className="eyebrow">
            Corrected · {CORRECTED.length} doc claims now match the code
          </h2>
          <ul className="corrected">
            {CORRECTED.map((x) => (
              <li key={x.id}>
                <span className="mono">{x.id}</span> {x.was} <strong>Now:</strong> {x.now}{" "}
                <span className="mono src">{x.where}</span>
              </li>
            ))}
          </ul>
        </section>
        <p className="cap" style={{ marginTop: 12 }}>
          Re-run on 2026-12-12 with no installs: the 8 labs, both vision gates, the replay engine, platform/edge and
          scripts tests. Backend and browser tests were not run in that pass (web framework not installed). Policy,
          archive and site names are replaced with neutral labels.
        </p>
      </div>
    </section>
  );
}

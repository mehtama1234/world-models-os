"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { base } from "@/lib/api";
import type { Report, Score, Transfer } from "@/components/ReleaseBenchmark";
import { BENCH_DOC } from "../content";
import { useLive } from "../live";
import { Accent } from "../ui";

/** The design compares trial orders at a two-pair budget per checklist. */
const CAP = 2;
const ORDER_LABEL: Record<string, string> = {
  WorldOS: "WorldOS",
  "Frozen gap": "Frozen gap",
  Checklist: "Chronological checklist",
};
const ORDER_INDEX: Record<string, number> = { WorldOS: 1, "Frozen gap": 2, Checklist: 3 };

type Study = { study_key: string; artifact: string; frozen_at: string; release_template: boolean };
type Row = {
  id: string;
  order: string;
  cohort: string;
  checklists: number;
  releaseWorthy: number;
  settled: Score | undefined;
  full: Score | undefined;
  endpoint: string;
  digest: string;
  doc?: string;
};

function rowsFor(
  key: "a" | "b",
  cohort: string,
  scores: Score[],
  checklists: number,
  releaseWorthy: number,
  panelSize: number,
  endpoint: string,
  digest: string,
): Row[] {
  const strategies = Array.from(new Set(scores.map((s) => s.strategy)));
  if (!checklists) return [];
  return strategies.map((strategy) => ({
    id: key + strategy,
    order: ORDER_LABEL[strategy] ?? strategy,
    cohort: `${cohort} · ${checklists} checklists`,
    checklists,
    releaseWorthy,
    settled: scores.find((s) => s.strategy === strategy && s.budget_pairs === CAP),
    full: scores.find((s) => s.strategy === strategy && s.budget_pairs === panelSize),
    endpoint,
    digest,
    doc: BENCH_DOC[key + (ORDER_INDEX[strategy] ?? "")],
  }));
}

function Ghost({ source }: { source: string }) {
  return (
    <span className="ghosttag" data-ghost={source}>
      — · source: {source}
    </span>
  );
}

export default function BenchPicking() {
  const bench = useLive<Report & { sha256: string }>("/picking/release-benchmark");
  const transfer = useLive<Transfer & { sha256: string }>("/picking/site-transfer");
  const studies = useLive<Study[]>("/picking/studies");
  const [q, setQ] = useState("");
  const [selId, setSelId] = useState<string | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const detail = useRef<HTMLElement>(null);
  const retried = useRef(false);

  const loading = bench.loading || transfer.loading;
  const error = bench.error || transfer.error;
  const ready = Boolean(bench.data && transfer.data);

  const rows = useMemo(() => {
    if (!bench.data || !transfer.data) return [];
    const b = bench.data, t = transfer.data, size = b.protocol.panel_size;
    return [
      ...rowsFor(
        "a",
        "Site A",
        b.scores,
        b.panels.length,
        b.panels.filter((p) => p.oracle === "RELEASE").length,
        size,
        "/picking/release-benchmark",
        b.sha256,
      ),
      ...rowsFor(
        "b",
        "Other sites",
        t.scores,
        t.hold_count + t.release_count,
        t.release_count,
        size,
        "/picking/site-transfer",
        t.sha256,
      ),
    ];
  }, [bench.data, transfer.data]);

  useEffect(() => {
    if (ready && retried.current) {
      retried.current = false;
      heading.current?.focus();
    }
  }, [ready]);

  function retry() {
    retried.current = true;
    if (bench.error) bench.reload();
    if (transfer.error) transfer.reload();
  }

  const needle = q.trim().toLowerCase();
  const shown = rows.filter((r) => !needle || (r.order + " " + r.cohort).toLowerCase().includes(needle));
  const sel = shown.find((r) => r.id === selId);
  const protocol = bench.data?.protocol;
  const noReleaseWorthy = rows.length > 0 && rows.every((r) => r.releaseWorthy === 0);

  let view: React.ReactNode;
  if (error) {
    view = (
      <div className="notice errbox" role="alert" data-state="error">
        <div>
          <p className="eyebrow">Error</p>
          <p style={{ margin: "4px 0 0", fontSize: 17 }}>The picking cell could not load the replay benchmark.</p>
          <p className="mono" style={{ margin: "4px 0 0", fontSize: 13 }}>
            {error}
          </p>
        </div>
        <button className="cta" type="button" onClick={retry}>
          Retry
        </button>
      </div>
    );
  } else if (loading || !ready) {
    view = (
      <div aria-busy="true" data-state="loading">
        <p className="sr">Loading trial orders…</p>
        <div className="skel-rows" aria-hidden="true">
          {[1, 2, 3, 4, 5].map((k) => (
            <div key={k} className="skel-row">
              <span />
              <span />
              <span />
            </div>
          ))}
        </div>
        <p className="cap" style={{ marginTop: 12 }}>
          Loading — ghost rows stand in until the list arrives.
        </p>
      </div>
    );
  } else if (!rows.length) {
    view = (
      <div className="notice ghostbox" data-state="empty">
        <div>
          <p className="eyebrow">Empty</p>
          <p style={{ margin: "4px 0 0", fontSize: 17 }}>
            The replay has no complete checklists yet, so there is nothing to compare.
          </p>
        </div>
      </div>
    );
  } else if (!shown.length) {
    view = (
      <div className="notice ghostbox" data-state="no-match">
        <div>
          <p className="eyebrow">Empty</p>
          <p style={{ margin: "4px 0 0", fontSize: 17 }}>No trial orders match “{q}”.</p>
        </div>
        <button className="cta ghost" type="button" onClick={() => setQ("")}>
          Clear search
        </button>
      </div>
    );
  } else {
    view = (
      <div data-state="populated">
        <p className="mono" style={{ fontSize: 13, margin: "0 0 8px" }} aria-live="polite">
          {shown.length} of {rows.length} trial orders
        </p>
        <div className="tbl-wrap">
          <table data-testid="bench-table">
            <caption className="sr">Which trial order settles the release sooner?</caption>
            <thead>
              <tr>
                <th scope="col">Trial order</th>
                <th scope="col">Cohort</th>
                <th scope="col">Settled at {CAP}-pair cap</th>
                <th scope="col">Total pairs</th>
                <th scope="col">Unnecessary holds</th>
                <th scope="col">Cycle hours</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.id} className={r.id === selId ? "sel" : undefined} data-row={r.id}>
                  <td>
                    <button
                      type="button"
                      className="rowbtn"
                      aria-pressed={r.id === selId}
                      onClick={() => {
                        setSelId(r.id);
                        requestAnimationFrame(() => detail.current?.focus());
                      }}
                    >
                      {r.order}
                    </button>
                  </td>
                  <td>{r.cohort}</td>
                  <td className="mono">{r.settled ? `${r.settled.conclusive}/${r.checklists}` : <Ghost source="no score at this cap" />}</td>
                  <td className="mono">{r.full ? r.full.spent_pairs : <Ghost source="no full-budget score" />}</td>
                  <td className="mono">
                    {r.releaseWorthy && r.full ? r.full.unnecessary_holds : <Ghost source="release-worthy checklists" />}
                  </td>
                  <td>
                    <Ghost source="pilot timing records" />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {sel && (
          <aside id="detail" ref={detail} tabIndex={-1} className="card detail" aria-label="Selected trial order">
            <p className="eyebrow">Selected</p>
            <h3>
              {sel.order} · {sel.cohort}
            </h3>
            <dl>
              <dt>Settled at {CAP} pairs</dt>
              <dd>{sel.settled ? `${sel.settled.conclusive} of ${sel.checklists}` : "—"}</dd>
              <dt>Pairs to settle all</dt>
              <dd>{sel.full?.spent_pairs ?? "—"}</dd>
              <dt>Missed failures</dt>
              <dd>{sel.full?.misses ?? "—"}</dd>
              <dt>Weighted loss</dt>
              <dd>{sel.full?.loss ?? "—"}</dd>
              <dt>Source</dt>
              <dd className="mono">
                GET <a href={base + sel.endpoint}>{"/api/v1" + sel.endpoint}</a>
              </dd>
              <dt>Report SHA-256</dt>
              <dd className="mono">{sel.digest}</dd>
              {sel.doc && (
                <>
                  <dt>Documented at</dt>
                  <dd className="mono">{sel.doc}</dd>
                </>
              )}
            </dl>
          </aside>
        )}
      </div>
    );
  }

  return (
    <section className="sec" style={{ paddingTop: 36 }}>
      <div className="wrap">
        <p className="eyebrow">Sheet 05 · the main screen · picking cell</p>
        <h1 ref={heading} id="app-h" tabIndex={-1} style={{ marginTop: 10, maxWidth: "26ch" }}>
          <Accent text="Which trial order settles the release sooner? *Fewer pairs, same decision.*" />
        </h1>
        <p className="lead">
          The replay benchmark from the picking cell: three ways to order physical trials, scored on two cohorts of
          archive sessions.
        </p>

        <div className="grid g4" style={{ marginTop: 28 }} data-testid="bench-tiles">
          <div className="card stat">
            <p className="eyebrow">Live studies</p>
            {studies.loading ? (
              <b aria-busy="true">…</b>
            ) : studies.error ? (
              <>
                <b className="ghostnum">—</b>
                <p role="alert">Could not list studies. {studies.error}</p>
                <button className="cta ghost" type="button" onClick={studies.reload}>
                  Retry
                </button>
              </>
            ) : studies.data && studies.data.length ? (
              <>
                <b className="num" data-testid="bench-study-count">
                  {studies.data.length}
                </b>
                <p>Latest frozen {studies.data[0].frozen_at.slice(0, 10)}.</p>
              </>
            ) : (
              <>
                <b className="ghostnum" data-testid="bench-study-count">
                  0
                </b>
                <p>No study yet. Freeze a comparison to start one.</p>
                <Link href="/picking" prefetch={false}>
                  Freeze a comparison
                </Link>
              </>
            )}
            <p className="mono" style={{ fontSize: 13 }}>
              GET /api/v1/picking/studies
            </p>
          </div>
          <div className="card ghostcard stat" data-ghost="hours">
            <p className="eyebrow">Unknown · hours</p>
            <b className="ghostnum">—</b>
            <p>Measured cycle and reset hours</p>
            <p className="src">ghost tag · needs: pilot timing records</p>
          </div>
          <div className="card ghostcard stat" data-ghost="reduction">
            <p className="eyebrow">Unknown · reduction</p>
            <b className="ghostnum">—</b>
            <p>Physical-hours reduction achieved</p>
            <p className="src">ghost tag · needs: a completed pilot against both baselines</p>
          </div>
          <div className="card ghostcard stat" data-ghost="tolerance">
            <p className="eyebrow">Unknown · tolerance</p>
            <b className="ghostnum">—</b>
            <p>Agreed miss tolerance</p>
            <p className="src">ghost tag · needs: a frozen pilot protocol</p>
          </div>
        </div>

        <form className="controls" role="search" onSubmit={(e) => e.preventDefault()}>
          <div className="field" style={{ flex: "1 1 260px", maxWidth: 420 }}>
            <label htmlFor="q">Search trial orders</label>
            <input id="q" type="search" autoComplete="off" value={q} onChange={(e) => setQ(e.target.value)} />
            <span className="hint">Filters the list. Nothing leaves this page.</span>
          </div>
        </form>

        <div id="view" aria-live="polite">
          {view}
        </div>

        <p className="cap" style={{ marginTop: 16 }}>
          {protocol ? (
            <>
              Live from GET /api/v1/picking/release-benchmark and /picking/site-transfer. Each checklist holds{" "}
              {protocol.panel_size} matched pairs and allows {protocol.allowed_failed_pairs} failed{" "}
              {protocol.allowed_failed_pairs === 1 ? "pair" : "pairs"}; a missed
              failure costs {protocol.miss_cost} units and an unnecessary hold {protocol.unnecessary_hold_cost}.{" "}
              {noReleaseWorthy &&
                "Every complete checklist in these cohorts required a hold, so the replay cannot yet show unnecessary holds."}{" "}
              Hatched cells have no endpoint yet.
            </>
          ) : (
            <>Values come from GET /api/v1/picking/release-benchmark and /picking/site-transfer. Hatched cells have no endpoint yet.</>
          )}
        </p>
        <p style={{ marginTop: 12 }}>
          <Link href="/picking" prefetch={false}>
            Open the full picking cell workspace
          </Link>
        </p>
      </div>
    </section>
  );
}

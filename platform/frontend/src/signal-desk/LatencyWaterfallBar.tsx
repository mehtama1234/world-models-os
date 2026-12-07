"use client";
/**
 * Ported from @mehtama1234/signal-desk-ui (src/charts/LatencyWaterfallBar.tsx).
 * Self-contained client component with zero external npm dependencies.
 */
import { forwardRef, useId, useState } from "react";
import type { KeyboardEvent, ReactNode } from "react";
import "./charts.css";

function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

export type LatencyStatusKind =
  | "public"
  | "company"
  | "reading"
  | "proposal"
  | "illustrative";

const STATUS_LABELS: Record<LatencyStatusKind, string> = {
  public: "Public evidence",
  company: "Company report",
  reading: "Our reading",
  proposal: "Our proposal",
  illustrative: "Synthetic probe",
};

function fmtMs(v: number): string {
  const rounded = Math.round(v * 10) / 10;
  return Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
}

const LATENCY_BAR = {
  totalLabel: "Total latency",
  slaLabel: (ms: number) => `SLA ${fmtMs(ms)} ms`,
  withinBudget: (total: number, sla: number) =>
    `${fmtMs(total)} ms total · ${fmtMs(sla - total)} ms under ${fmtMs(sla)} ms ceiling`,
  overBudget: (total: number, sla: number) =>
    `${fmtMs(total)} ms total · ${fmtMs(total - sla)} ms over ${fmtMs(sla)} ms ceiling`,
  stageShare: (ms: number, pct: number) => `${fmtMs(ms)} ms (${pct}% of total)`,
  stageColumn: "Stage",
  msColumn: "Latency (ms)",
  shareColumn: "Share",
  noteColumn: "Note",
  selectStage: "Pick a stage to read its millisecond share.",
} as const;

export interface LatencyStage {
  id: string;
  label: string;
  /** Non-negative stage latency in milliseconds. */
  ms: number;
  note?: string;
}

export interface LatencyWaterfallBarProps {
  title: string;
  subtitle?: string;
  stages: readonly LatencyStage[];
  /** SLA ceiling in milliseconds (e.g. 50). */
  slaMs: number;
  /** Optional explicit max scale in ms (defaults to max(totalMs, slaMs) * 1.12). */
  maxMs?: number;
  status?: LatencyStatusKind;
  source?: string;
  /** Start with the figures-as-text table open. */
  showText?: boolean;
  className?: string;
}

const SLOT_CLASSES = [
  "is-s1",
  "is-s2",
  "is-s3",
  "is-s4",
  "is-s5",
  "is-other",
] as const;

function slotFor(index: number): string {
  return SLOT_CLASSES[Math.min(index, SLOT_CLASSES.length - 1)]!;
}

function safeFinite(v: number): number {
  return Number.isFinite(v) && v >= 0 ? v : 0;
}

/**
 * Compact horizontal stacked millisecond latency budget bar with an SLA ceiling line,
 * keyboard-accessible stage picker, and a "The figures as text" table twin. Scale always starts at 0 ms.
 */
export const LatencyWaterfallBar = forwardRef<
  HTMLDivElement,
  LatencyWaterfallBarProps
>(function LatencyWaterfallBar(
  {
    title,
    subtitle,
    stages,
    slaMs,
    maxMs,
    status = "illustrative",
    source,
    showText = false,
    className,
  },
  ref,
) {
  const reactId = useId();
  const tid = `lwf-${reactId.replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const [picked, setPicked] = useState<number>(0);

  const safeSla = safeFinite(slaMs);
  const totalMs = stages.reduce((acc, s) => acc + safeFinite(s.ms), 0);
  const scaleMax = Math.max(
    maxMs ?? Math.ceil(Math.max(totalMs, safeSla, 1) * 1.12),
    totalMs,
    safeSla,
    1,
  );
  const over = totalMs > safeSla;

  const width = 560;
  const padX = 12;
  const barW = width - padX * 2;
  const barY = 26;
  const barH = 30;
  const xOf = (v: number) => padX + (v / scaleMax) * barW;

  let cursor = 0;
  const segments = stages.map((stage, i) => {
    const val = safeFinite(stage.ms);
    const x = xOf(cursor);
    const w = (val / scaleMax) * barW;
    cursor += val;
    const pct = totalMs > 0 ? Math.round((val / totalMs) * 100) : 0;
    return { stage, index: i, val, x, w, pct, slot: slotFor(i) };
  });

  const slaX = xOf(safeSla);
  const safePicked = stages.length > 0 ? Math.min(picked, stages.length - 1) : -1;
  const active = safePicked >= 0 ? segments[safePicked] : undefined;

  const onStageKey = (e: KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (!stages.length) return;
    if (e.key === "ArrowRight") {
      e.preventDefault();
      setPicked((index + 1) % stages.length);
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      setPicked((index - 1 + stages.length) % stages.length);
    }
  };

  const verdictText = over
    ? LATENCY_BAR.overBudget(totalMs, safeSla)
    : LATENCY_BAR.withinBudget(totalMs, safeSla);

  const slaLabelX = Math.max(padX + 42, Math.min(slaX, width - padX - 42));
  const slaLabelAnchor: "start" | "middle" | "end" =
    slaX < padX + 46 ? "start" : slaX > width - padX - 46 ? "end" : "middle";

  const rows: ReactNode[][] = [
    ...segments.map((seg) => [
      seg.stage.label,
      `${fmtMs(seg.val)} ms`,
      `${seg.pct}%`,
      seg.stage.note ?? "—",
    ]),
    [
      LATENCY_BAR.totalLabel,
      `${fmtMs(totalMs)} ms`,
      "100%",
      LATENCY_BAR.slaLabel(safeSla),
    ],
  ];

  return (
    <div ref={ref} className={cx("sd-lwf", className)}>
      <figure className="sd-chart" aria-labelledby={tid}>
        <figcaption className="sd-chart__head">
          <span className="sd-chart__title" id={tid}>
            {title}
          </span>
          {subtitle && <span className="sd-chart__sub">{subtitle}</span>}
          <span className="sd-chart__tags">
            <span className={cx("sd-tag", `sd-tag--${status}`)}>
              {STATUS_LABELS[status]}
            </span>
          </span>
        </figcaption>

        <div className="sd-chart__body">
          <div className="sd-lwf__summary">
            <p className={cx("sd-lwf__verdict", over && "is-over")}>
              {verdictText}
            </p>
            <span
              className={cx(
                "sd-badge",
                "sd-badge--status",
                over ? "sd-badge--hold" : "sd-badge--current",
              )}
            >
              <span className="sd-badge__dot" aria-hidden="true" />
              {LATENCY_BAR.slaLabel(safeSla)}
            </span>
          </div>

          <svg
            className="sd-lwf__svg"
            viewBox={`0 0 ${width} 82`}
            role="img"
            aria-label={`${title}. ${verdictText}`}
          >
            <rect
              className="sd-lwf__track"
              x={padX}
              y={barY}
              width={barW}
              height={barH}
              rx="4"
            />
            {segments.map((seg) => (
              <rect
                key={seg.stage.id}
                className={cx(
                  "sd-lwf__seg",
                  seg.slot,
                  safePicked === seg.index && "is-picked",
                )}
                x={seg.x}
                y={barY}
                width={Math.max(seg.w, seg.val > 0 ? 2 : 0)}
                height={barH}
                onClick={() => setPicked(seg.index)}
              />
            ))}
            <line
              className={cx("sd-lwf__sla", over && "is-over")}
              x1={slaX}
              x2={slaX}
              y1={14}
              y2={barY + barH + 8}
            />
            <text
              className={cx("sd-lwf__sla-text", over && "is-over")}
              x={slaLabelX}
              y={12}
              textAnchor={slaLabelAnchor}
            >
              {LATENCY_BAR.slaLabel(safeSla)}
            </text>
            <text
              className="sd-lwf__tick"
              x={padX}
              y={barY + barH + 22}
              textAnchor="start"
            >
              0 ms
            </text>
            <text
              className="sd-lwf__tick"
              x={padX + barW}
              y={barY + barH + 22}
              textAnchor="end"
            >
              {fmtMs(scaleMax)} ms
            </text>
          </svg>

          {segments.length > 0 && (
            <div className="sd-lwf__chips" role="group" aria-label={title}>
              {segments.map((seg) => (
                <button
                  key={seg.stage.id}
                  type="button"
                  className="sd-lwf__chip"
                  aria-pressed={safePicked === seg.index}
                  onClick={() => setPicked(seg.index)}
                  onKeyDown={(e) => onStageKey(e, seg.index)}
                >
                  <span
                    className={cx("sd-lwf__swatch", seg.slot)}
                    aria-hidden="true"
                  />
                  <span>
                    {seg.stage.label}: {fmtMs(seg.val)} ms
                  </span>
                </button>
              ))}
            </div>
          )}

          <p className="sd-lwf__readout" role="status" aria-live="polite">
            {active ? (
              <>
                <strong>{active.stage.label}</strong>
                {LATENCY_BAR.stageShare(active.val, active.pct)}
                {active.stage.note ? ` · ${active.stage.note}` : ""}
              </>
            ) : (
              LATENCY_BAR.selectStage
            )}
          </p>
        </div>

        <details className="sd-astext" open={showText}>
          <summary>The figures as text</summary>
          <div className="sd-ttwrap">
            <table className="sd-ttable">
              <caption>{`${title} — ${verdictText}`}</caption>
              <thead>
                <tr>
                  <th scope="col">{LATENCY_BAR.stageColumn}</th>
                  <th scope="col">{LATENCY_BAR.msColumn}</th>
                  <th scope="col">{LATENCY_BAR.shareColumn}</th>
                  <th scope="col">{LATENCY_BAR.noteColumn}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={i}>
                    {r.map((c, j) =>
                      j === 0 ? (
                        <th key={j} scope="row">
                          {c}
                        </th>
                      ) : (
                        <td key={j}>{c}</td>
                      ),
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>

        {source && <p className="sd-chart__source">Source: {source}</p>}
      </figure>
    </div>
  );
});

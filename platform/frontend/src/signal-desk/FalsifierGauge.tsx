"use client";
/**
 * Ported from @mehtama1234/signal-desk-ui (src/charts/FalsifierGauge.tsx).
 * Self-contained client component with zero external npm dependencies.
 */
import "./charts.css";

function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

/** One written rule on one metric: the line that would flip a verdict, and where the metric sits. */
export interface FalsifierGaugeRow {
  id: string;
  /** The rule as written ("External gates < 6"). */
  label: string;
  /** Where the numbers come from. */
  source?: string;
  op: "<" | "<=" | ">" | ">=" | "==";
  threshold: number;
  /** The metric's last value; null when the metric is missing (no dot: the rule cannot trip). */
  latest: number | null;
  /** The value before; drawn as an open dot joined to the last one. */
  prior?: number | null;
  /** The top of this metric's own scale; the scale always starts at zero. */
  scale: number;
  /** Unit after numbers ("%", " / 6 gates"). */
  unit?: string;
  /** The status in words ("Holding", "Tripped", "Cannot trip: not measured"). */
  status: string;
}

export interface FalsifierGaugeProps {
  rows: FalsifierGaugeRow[];
  /** Words for the threshold mark ("< 6 trips"). */
  tripsLabel?: (row: FalsifierGaugeRow) => string;
  /** The row's name for screen readers. */
  rowAria?: (row: FalsifierGaugeRow) => string;
  className?: string;
}

const W = 520;
const PAD_X = 8;
const num = (v: number) => String(v).replace("-", "−");
const opText = (op: string) => op.replace("<=", "≤").replace(">=", "≥");
const defaultTrips = (r: FalsifierGaugeRow) =>
  `${opText(r.op)} ${num(r.threshold)}${r.unit ?? ""} trips`;
const values = (r: FalsifierGaugeRow) =>
  r.latest === null
    ? "Not measured"
    : `${r.prior != null ? `${num(r.prior)}${r.unit ?? ""} → ` : ""}${num(r.latest)}${r.unit ?? ""}`;
const defaultAria = (r: FalsifierGaugeRow) =>
  `${r.label}: ${values(r)}; ${defaultTrips(r)}; ${r.status}`;

/**
 * Falsifier gauges: each rule on its own metric's scale from zero, the threshold as one accent line,
 * the last value a filled dot and the prior an open dot joined to it. A missing metric draws no dot,
 * only a dashed box: a rule cannot trip on missing data. Different metrics never share a scale.
 */
export function FalsifierGauge({
  rows,
  tripsLabel = defaultTrips,
  rowAria = defaultAria,
  className,
}: FalsifierGaugeProps) {
  return (
    <div className={cx("sd-fg", className)}>
      {rows.map((r) => {
        const safeScale = r.scale > 0 ? r.scale : 1;
        const x = (v: number) =>
          PAD_X + (Math.min(Math.max(v, 0), safeScale) / safeScale) * (W - PAD_X * 2);
        const tripped = /trip/i.test(r.status) && !/cannot/i.test(r.status);
        return (
          <div key={r.id} className="sd-fg__row" role="img" aria-label={rowAria(r)}>
            <div className="sd-fg__name" aria-hidden="true">
              <b>{r.label}</b>
              {r.source && <span>{r.source}</span>}
              <span className="sd-fg__trips">{tripsLabel(r)}</span>
            </div>
            <div className="sd-fg__track" aria-hidden="true">
              <svg viewBox={`0 0 ${W} 36`} className="sd-fg__svg">
                <rect className="sd-fg__axis" x={PAD_X} y="17" width={W - PAD_X * 2} height="2" />
                {r.latest === null && (
                  <rect
                    className="sd-fg__gap"
                    x={x(safeScale * 0.04)}
                    y="8"
                    width={Math.max(0, x(safeScale * 0.54) - x(safeScale * 0.04))}
                    height="20"
                  />
                )}
                {r.latest !== null && r.prior != null && (
                  <line
                    className="sd-fg__move"
                    x1={x(r.prior)}
                    x2={x(r.latest)}
                    y1="18"
                    y2="18"
                  />
                )}
                <line
                  className="sd-fg__line"
                  x1={x(r.threshold)}
                  x2={x(r.threshold)}
                  y1="2"
                  y2="34"
                />
                {r.latest !== null && r.prior != null && (
                  <circle className="sd-fg__prior" cx={x(r.prior)} cy="18" r="6" />
                )}
                {r.latest !== null && (
                  <circle className="sd-fg__dot" cx={x(r.latest)} cy="18" r="7" />
                )}
              </svg>
              <div className="sd-fg__ticks">
                <span>0</span>
                <span>{`${num(r.scale)}${r.unit ?? ""}`}</span>
              </div>
            </div>
            <div className="sd-fg__val" aria-hidden="true">
              <span>{values(r)}</span>
              <b className={tripped ? "is-trip" : r.latest === null ? "is-gap" : undefined}>
                {r.status}
              </b>
            </div>
          </div>
        );
      })}
    </div>
  );
}

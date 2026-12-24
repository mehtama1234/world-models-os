"use client";

import { useState } from "react";

export interface ParetoAdapterPoint {
  name: string;
  latency_ms: number;
  utility: number;
  psnr?: number;
  visual_proxy?: number;
  cost_per_1000_decisions_usd?: number;
  on_pareto_frontier?: boolean;
  proxy_inversion?: boolean;
}

interface ParetoScatterPlotProps {
  adapters: ParetoAdapterPoint[];
  paretoNames?: string[];
}

export function ParetoScatterPlot({
  adapters,
  paretoNames = [],
}: ParetoScatterPlotProps) {
  const [activeName, setActiveName] = useState<string | null>(null);

  const paretoSet = new Set(paretoNames);
  const points = adapters.map((adapter) => {
    const isPareto =
      adapter.on_pareto_frontier ?? paretoSet.has(adapter.name);
    const isProxyTrap = Boolean(adapter.proxy_inversion);
    return {
      ...adapter,
      isPareto,
      isProxyTrap,
    };
  });

  // Compute safe axis domains
  const latencies = points.map((p) => p.latency_ms);
  const utilities = points.map((p) => p.utility);

  const rawMinX = latencies.length ? Math.min(...latencies) : 0;
  const rawMaxX = latencies.length ? Math.max(...latencies) : 200;
  const xPad = Math.max(15, (rawMaxX - rawMinX) * 0.14);
  const minX = Math.max(0, Math.floor((rawMinX - xPad) / 10) * 10);
  const maxX = Math.ceil((rawMaxX + xPad) / 10) * 10 || 200;

  const rawMinY = utilities.length ? Math.min(...utilities) : 0;
  const rawMaxY = utilities.length ? Math.max(...utilities) : 100;
  const minY = Math.max(0, Math.floor((rawMinY - 10) / 10) * 10);
  const maxY = Math.min(100, Math.ceil((rawMaxY + 8) / 10) * 10) || 100;

  // Plot geometry in 680x300 viewBox
  const width = 680;
  const height = 300;
  const padLeft = 62;
  const padRight = 24;
  const padTop = 22;
  const padBottom = 52;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const scaleX = (v: number) =>
    padLeft + ((v - minX) / Math.max(1, maxX - minX)) * plotW;
  const scaleY = (v: number) =>
    padTop + plotH - ((v - minY) / Math.max(1, maxY - minY)) * plotH;

  const xTicks = 5;
  const yTicks = 4;

  const xTickValues = Array.from(
    { length: xTicks + 1 },
    (_, i) => minX + ((maxX - minX) * i) / xTicks,
  );
  const yTickValues = Array.from(
    { length: yTicks + 1 },
    (_, i) => minY + ((maxY - minY) * i) / yTicks,
  );

  // Pareto frontier polyline sorted by ascending latency
  const paretoPoints = points
    .filter((p) => p.isPareto)
    .sort((a, b) => a.latency_ms - b.latency_ms);
  const paretoPolyline = paretoPoints
    .map((p) => `${scaleX(p.latency_ms).toFixed(1)},${scaleY(p.utility).toFixed(1)}`)
    .join(" ");

  const activePoint =
    points.find((p) => p.name === activeName) ??
    paretoPoints[0] ??
    points[0] ??
    null;

  return (
    <div
      style={{
        marginTop: "14px",
        marginBottom: "18px",
        padding: "14px",
        background: "var(--paper)",
        border: "1px solid var(--line)",
        maxWidth: "100%",
        boxSizing: "border-box",
      }}
    >
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "8px",
          marginBottom: "10px",
        }}
      >
        <strong
          style={{
            fontFamily: '"Barlow Condensed", "Arial Narrow", Arial, sans-serif',
            letterSpacing: "0.08em",
            textTransform: "uppercase",
            fontSize: "13px",
            color: "var(--ink)",
          }}
        >
          Cost-Utility Pareto Frontier
        </strong>

        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: "12px",
            fontSize: "12px",
            color: "var(--mute)",
          }}
        >
          <span>
            <span style={{ color: "var(--ink)", fontWeight: 700 }}>●</span> Pareto
            frontier
          </span>
          <span>
            <span style={{ color: "var(--rust)", fontWeight: 700 }}>◆</span> Proxy
            inversion trap
          </span>
          <span>
            <span style={{ color: "var(--mute)", fontWeight: 700 }}>●</span>{" "}
            Dominated
          </span>
        </div>
      </div>

      <svg
        data-testid="arena-pareto-svg"
        role="img"
        aria-label="Pareto frontier scatter plot of adapter latency versus physical utility"
        viewBox="0 0 680 300"
        style={{ width: "100%", height: "auto", display: "block", maxWidth: "100%" }}
      >
        {/* Plot background */}
        <rect
          x={padLeft}
          y={padTop}
          width={plotW}
          height={plotH}
          fill="var(--card)"
          stroke="var(--line)"
          strokeWidth={1}
        />

        {/* Horizontal gridlines + Y ticks */}
        {yTickValues.map((val, idx) => {
          const y = scaleY(val);
          return (
            <g key={`y-${idx}`}>
              <line
                x1={padLeft}
                y1={y}
                x2={padLeft + plotW}
                y2={y}
                stroke="var(--line)"
                strokeDasharray="3 3"
                strokeWidth={0.8}
              />
              <text
                x={padLeft - 8}
                y={y + 4}
                textAnchor="end"
                fill="var(--mute)"
                fontSize="10.5"
                fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
              >
                {val.toFixed(0)}
              </text>
            </g>
          );
        })}

        {/* Vertical gridlines + X ticks */}
        {xTickValues.map((val, idx) => {
          const x = scaleX(val);
          return (
            <g key={`x-${idx}`}>
              <line
                x1={x}
                y1={padTop}
                x2={x}
                y2={padTop + plotH}
                stroke="var(--line)"
                strokeDasharray="3 3"
                strokeWidth={0.8}
              />
              <text
                x={x}
                y={padTop + plotH + 16}
                textAnchor="middle"
                fill="var(--mute)"
                fontSize="10.5"
                fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
              >
                {val.toFixed(0)}
              </text>
            </g>
          );
        })}

        {/* Axis lines */}
        <line
          x1={padLeft}
          y1={padTop + plotH}
          x2={padLeft + plotW}
          y2={padTop + plotH}
          stroke="var(--ink)"
          strokeWidth={1.2}
        />
        <line
          x1={padLeft}
          y1={padTop}
          x2={padLeft}
          y2={padTop + plotH}
          stroke="var(--ink)"
          strokeWidth={1.2}
        />

        {/* Axis labels */}
        <text
          x={padLeft + plotW / 2}
          y={height - 12}
          textAnchor="middle"
          fill="var(--ink)"
          fontSize="11.5"
          fontWeight="700"
          fontFamily='"Barlow Condensed", "Arial Narrow", Arial, sans-serif'
          letterSpacing="0.06em"
        >
          Latency (ms) — lower is faster
        </text>
        <text
          x={18}
          y={padTop + plotH / 2}
          textAnchor="middle"
          fill="var(--ink)"
          fontSize="11.5"
          fontWeight="700"
          fontFamily='"Barlow Condensed", "Arial Narrow", Arial, sans-serif'
          letterSpacing="0.06em"
          transform={`rotate(-90 18 ${padTop + plotH / 2})`}
        >
          Physical Utility — higher is better
        </text>

        {/* Pareto frontier connecting polyline */}
        {paretoPoints.length >= 2 && (
          <polyline
            data-testid="arena-pareto-frontier-line"
            points={paretoPolyline}
            fill="none"
            stroke="var(--ink)"
            strokeWidth={2.5}
            strokeLinejoin="round"
          />
        )}

        {/* Adapter points */}
        {points.map((point, idx) => {
          const cx = scaleX(point.latency_ms);
          const cy = scaleY(point.utility);
          const isActive = activePoint?.name === point.name;
          const anchorEnd = cx > padLeft + plotW * 0.68;
          const labelX = anchorEnd ? cx - 12 : cx + 12;
          const labelY =
            cy < padTop + 20 ? cy + 14 : cy > padTop + plotH - 14 ? cy - 8 : cy + (idx % 2 === 0 ? -8 : 13);

          return (
            <g
              key={point.name}
              data-testid="arena-pareto-point"
              data-adapter={point.name}
              data-pareto={point.isPareto ? "true" : "false"}
              data-proxy-inversion={point.isProxyTrap ? "true" : "false"}
              tabIndex={0}
              role="button"
              aria-label={`${point.name}: latency ${point.latency_ms.toFixed(1)} ms, utility ${point.utility.toFixed(1)}`}
              onMouseEnter={() => setActiveName(point.name)}
              onClick={() => setActiveName(point.name)}
              onFocus={() => setActiveName(point.name)}
              style={{ cursor: "pointer" }}
            >
              {point.isProxyTrap ? (
                <>
                  <circle
                    cx={cx}
                    cy={cy}
                    r={isActive ? 13 : 11}
                    fill="none"
                    stroke="var(--rust)"
                    strokeWidth={1.8}
                    strokeDasharray="3 2"
                  />
                  <polygon
                    points={`${cx},${cy - 7} ${cx + 7},${cy} ${cx},${cy + 7} ${cx - 7},${cy}`}
                    fill="var(--rust)"
                    stroke="var(--ink)"
                    strokeWidth={isActive ? 1.8 : 1}
                  />
                </>
              ) : point.isPareto ? (
                <>
                  {isActive && (
                    <circle
                      cx={cx}
                      cy={cy}
                      r={11}
                      fill="none"
                      stroke="var(--ink)"
                      strokeWidth={1.5}
                    />
                  )}
                  <circle
                    cx={cx}
                    cy={cy}
                    r={7}
                    fill="var(--ink)"
                    stroke="var(--paper)"
                    strokeWidth={2}
                  />
                </>
              ) : (
                <>
                  {isActive && (
                    <circle
                      cx={cx}
                      cy={cy}
                      r={9}
                      fill="none"
                      stroke="var(--mute)"
                      strokeWidth={1.4}
                    />
                  )}
                  <circle
                    cx={cx}
                    cy={cy}
                    r={5.5}
                    fill="var(--mute)"
                    stroke="var(--paper)"
                    strokeWidth={1.5}
                  />
                </>
              )}

              <text
                x={labelX}
                y={labelY}
                textAnchor={anchorEnd ? "end" : "start"}
                fill={
                  point.isProxyTrap
                    ? "var(--rust)"
                    : point.isPareto
                      ? "var(--ink)"
                      : "var(--mute)"
                }
                fontSize="10.5"
                fontWeight={point.isPareto || point.isProxyTrap ? "700" : "500"}
                fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
              >
                {point.name.replaceAll("_", " ")}
                {point.isProxyTrap ? " (Proxy trap)" : ""}
              </text>
            </g>
          );
        })}
      </svg>

      {activePoint && (
        <div
          data-testid="arena-pareto-detail"
          style={{
            marginTop: "10px",
            padding: "8px 10px",
            background: "var(--sand)",
            borderLeft: `3px solid ${
              activePoint.isProxyTrap
                ? "var(--rust)"
                : activePoint.isPareto
                  ? "var(--ink)"
                  : "var(--mute)"
            }`,
            fontSize: "13px",
            color: "var(--ink)",
            display: "flex",
            flexWrap: "wrap",
            gap: "12px",
            alignItems: "center",
            overflowWrap: "anywhere",
          }}
        >
          <strong>{activePoint.name}</strong>
          <span>
            Utility: <strong>{activePoint.utility.toFixed(2)}</strong>
          </span>
          <span>
            Latency: <strong>{activePoint.latency_ms.toFixed(1)} ms</strong>
          </span>
          {(activePoint.visual_proxy !== undefined ||
            activePoint.psnr !== undefined) && (
            <span>
              Visual proxy:{" "}
              <strong>
                {(activePoint.visual_proxy ?? activePoint.psnr ?? 0).toFixed(2)}
              </strong>
            </span>
          )}
          {activePoint.cost_per_1000_decisions_usd !== undefined && (
            <span>
              Cost / 1k:{" "}
              <strong>
                ${activePoint.cost_per_1000_decisions_usd.toFixed(4)}
              </strong>
            </span>
          )}
          <span
            style={{
              padding: "2px 7px",
              fontSize: "11px",
              fontWeight: 700,
              letterSpacing: "0.08em",
              textTransform: "uppercase",
              background: activePoint.isProxyTrap
                ? "var(--rust)"
                : activePoint.isPareto
                  ? "var(--ink)"
                  : "var(--mute)",
              color: "var(--paper)",
            }}
          >
            {activePoint.isProxyTrap
              ? "PROXY INVERSION TRAP"
              : activePoint.isPareto
                ? "PARETO FRONTIER"
                : "DOMINATED"}
          </span>
        </div>
      )}
    </div>
  );
}

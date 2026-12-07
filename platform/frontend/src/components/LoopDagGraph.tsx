"use client";

import Link from "next/link";
import { useState } from "react";

export interface LoopDagStage {
  stage: string;
  status: string;
  artifact_sha256: string | null;
  summary: string;
}

interface LoopDagGraphProps {
  stages: LoopDagStage[];
}

interface StageMeta {
  shortLabel: string;
  href: string;
  linkLabel: string;
}

const STAGE_META_BY_NAME: Record<string, StageMeta> = {
  edge_telemetry_intake: {
    shortLabel: "Edge Intake",
    href: "/episodes",
    linkLabel: "1. Episodes",
  },
  retrain_recipe_compile: {
    shortLabel: "Retrain Guard",
    href: "/retrain",
    linkLabel: "2. Retrain",
  },
  aa203_safety_shield: {
    shortLabel: "AA203 Shield",
    href: "/wam",
    linkLabel: "3. WAM Shield",
  },
  pareto_arena_check: {
    shortLabel: "Pareto Arena",
    href: "/arena",
    linkLabel: "4. Arena",
  },
  decision_dossier_seal: {
    shortLabel: "Dossier Seal",
    href: "/dossier",
    linkLabel: "5. Dossier",
  },
  external_gates_boundary: {
    shortLabel: "External Gates",
    href: "/audit",
    linkLabel: "6. Audit",
  },
};

const FALLBACK_STAGE_LINKS: StageMeta[] = [
  { shortLabel: "Edge Intake", href: "/episodes", linkLabel: "1. Episodes" },
  { shortLabel: "Retrain Guard", href: "/retrain", linkLabel: "2. Retrain" },
  { shortLabel: "AA203 Shield", href: "/wam", linkLabel: "3. WAM Shield" },
  { shortLabel: "Pareto Arena", href: "/arena", linkLabel: "4. Arena" },
  { shortLabel: "Dossier Seal", href: "/dossier", linkLabel: "5. Dossier" },
  { shortLabel: "External Gates", href: "/audit", linkLabel: "6. Audit" },
];

function stageMeta(stageName: string, idx: number): StageMeta {
  return (
    STAGE_META_BY_NAME[stageName] ??
    FALLBACK_STAGE_LINKS[idx] ?? {
      shortLabel: stageName.replaceAll("_", " "),
      href: "/audit",
      linkLabel: `${idx + 1}. ${stageName}`,
    }
  );
}

function statusPalette(status: string): {
  stroke: string;
  badgeFill: string;
  badgeText: string;
  nodeFill: string;
  shortStatus: string;
} {
  if (status === "PASSED") {
    return {
      stroke: "#456657",
      badgeFill: "#456657",
      badgeText: "#f7f4ee",
      nodeFill: "#f7f4ee",
      shortStatus: "PASSED",
    };
  }
  if (status === "HALTED_GOVERNANCE_GATE") {
    return {
      stroke: "#c8522a",
      badgeFill: "#c8522a",
      badgeText: "#f7f4ee",
      nodeFill: "#fdf5f2",
      shortStatus: "HALTED",
    };
  }
  if (status === "SKIPPED_UPSTREAM_HALT") {
    return {
      stroke: "#c9c0b1",
      badgeFill: "#c9c0b1",
      badgeText: "#1d1815",
      nodeFill: "#f2eee6",
      shortStatus: "SKIPPED",
    };
  }
  if (status === "BOUNDARY_NOT_RUN" || status === "NOT_RUN") {
    return {
      stroke: "#635c53",
      badgeFill: "#635c53",
      badgeText: "#f7f4ee",
      nodeFill: "#f7f4ee",
      shortStatus: "NOT RUN",
    };
  }
  return {
    stroke: "#635c53",
    badgeFill: "#635c53",
    badgeText: "#f7f4ee",
    nodeFill: "#f7f4ee",
    shortStatus: status.slice(0, 12),
  };
}

function shortSha(sha: string | null | undefined): string {
  if (!sha) return "no digest";
  return sha.length > 10 ? `${sha.slice(0, 10)}…` : sha;
}

export function LoopDagGraph({ stages }: LoopDagGraphProps) {
  const [selectedIdx, setSelectedIdx] = useState<number | null>(null);
  const activeStage =
    selectedIdx !== null && stages[selectedIdx] ? stages[selectedIdx] : null;

  const nodeWidth = 136;
  const nodeHeight = 106;
  const gap = 24;
  const startX = 12;
  const startY = 22;

  return (
    <div
      style={{
        marginTop: "16px",
        padding: "14px",
        background: "#f7f4ee",
        border: "1px solid #c9c0b1",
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
            color: "#1d1815",
          }}
        >
          6-Stage Governance DAG
        </strong>
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: "10px",
            fontSize: "12px",
            color: "#635c53",
          }}
        >
          <span>
            <span style={{ color: "#456657", fontWeight: 700 }}>■</span> Passed
          </span>
          <span>
            <span style={{ color: "#c8522a", fontWeight: 700 }}>■</span> Halted
          </span>
          <span>
            <span style={{ color: "#c9c0b1", fontWeight: 700 }}>■</span> Skipped
          </span>
          <span>
            <span style={{ color: "#635c53", fontWeight: 700 }}>■</span>{" "}
            Boundary
          </span>
        </div>
      </div>

      <svg
        data-testid="loop-dag-svg"
        role="img"
        aria-label="Six-stage closed-loop governance pipeline diagram"
        viewBox="0 0 960 150"
        style={{ width: "100%", height: "auto", display: "block", maxWidth: "100%" }}
      >
        <defs>
          <marker
            id="loop-arrow-pass"
            viewBox="0 0 10 10"
            refX="8"
            refY="5"
            markerWidth="6"
            markerHeight="6"
            orient="auto-start-reverse"
          >
            <path d="M 0 1 L 10 5 L 0 9 z" fill="#456657" />
          </marker>
          <marker
            id="loop-arrow-halt"
            viewBox="0 0 10 10"
            refX="8"
            refY="5"
            markerWidth="6"
            markerHeight="6"
            orient="auto-start-reverse"
          >
            <path d="M 0 1 L 10 5 L 0 9 z" fill="#c8522a" />
          </marker>
          <marker
            id="loop-arrow-muted"
            viewBox="0 0 10 10"
            refX="8"
            refY="5"
            markerWidth="6"
            markerHeight="6"
            orient="auto-start-reverse"
          >
            <path d="M 0 1 L 10 5 L 0 9 z" fill="#c9c0b1" />
          </marker>
        </defs>

        {stages.map((stage, idx) => {
          const x = startX + idx * (nodeWidth + gap);
          const nextStage = stages[idx + 1];
          const palette = statusPalette(stage.status);
          const meta = stageMeta(stage.stage, idx);
          const isSelected = selectedIdx === idx;

          let edgeColor = "#456657";
          let markerId = "url(#loop-arrow-pass)";
          if (stage.status === "HALTED_GOVERNANCE_GATE") {
            edgeColor = "#c8522a";
            markerId = "url(#loop-arrow-halt)";
          } else if (
            stage.status === "SKIPPED_UPSTREAM_HALT" ||
            nextStage?.status === "SKIPPED_UPSTREAM_HALT"
          ) {
            edgeColor = "#c9c0b1";
            markerId = "url(#loop-arrow-muted)";
          }

          return (
            <g key={stage.stage}>
              {nextStage && (
                <line
                  x1={x + nodeWidth}
                  y1={startY + nodeHeight / 2}
                  x2={x + nodeWidth + gap - 2}
                  y2={startY + nodeHeight / 2}
                  stroke={edgeColor}
                  strokeWidth={2}
                  strokeDasharray={
                    edgeColor === "#c9c0b1" ? "4 3" : undefined
                  }
                  markerEnd={markerId}
                />
              )}

              <g
                data-testid="loop-dag-node"
                data-stage={stage.stage}
                data-status={stage.status}
                tabIndex={0}
                role="button"
                aria-label={`Stage ${idx + 1}: ${meta.shortLabel} (${stage.status})`}
                onClick={() =>
                  setSelectedIdx((prev) => (prev === idx ? null : idx))
                }
                onMouseEnter={() => setSelectedIdx(idx)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    setSelectedIdx((prev) => (prev === idx ? null : idx));
                  }
                }}
                style={{ cursor: "pointer" }}
              >
                <rect
                  x={x}
                  y={startY}
                  width={nodeWidth}
                  height={nodeHeight}
                  rx={4}
                  fill={palette.nodeFill}
                  stroke={isSelected ? "#1d1815" : palette.stroke}
                  strokeWidth={isSelected ? 2.5 : 2}
                />

                <rect
                  x={x}
                  y={startY}
                  width={nodeWidth}
                  height={24}
                  rx={3}
                  fill={palette.badgeFill}
                />
                <rect
                  x={x}
                  y={startY + 20}
                  width={nodeWidth}
                  height={4}
                  fill={palette.badgeFill}
                />

                <text
                  x={x + nodeWidth / 2}
                  y={startY + 16}
                  textAnchor="middle"
                  fill={palette.badgeText}
                  fontSize="10.5"
                  fontWeight="700"
                  fontFamily='"Barlow Condensed", "Arial Narrow", Arial, sans-serif'
                  letterSpacing="0.08em"
                >
                  {palette.shortStatus}
                </text>

                <text
                  x={x + 10}
                  y={startY + 46}
                  fill="#635c53"
                  fontSize="10"
                  fontWeight="700"
                  fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
                >
                  STAGE 0{idx + 1}
                </text>

                <text
                  x={x + 10}
                  y={startY + 66}
                  fill="#1d1815"
                  fontSize="12.5"
                  fontWeight="700"
                  fontFamily="Georgia, serif"
                >
                  {meta.shortLabel}
                </text>

                <text
                  x={x + 10}
                  y={startY + 90}
                  fill="#635c53"
                  fontSize="9.5"
                  fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
                >
                  {shortSha(stage.artifact_sha256)}
                </text>
              </g>
            </g>
          );
        })}
      </svg>

      {activeStage && (
        <div
          style={{
            marginTop: "10px",
            padding: "8px 10px",
            background: "#ece4d7",
            borderLeft: `3px solid ${statusPalette(activeStage.status).stroke}`,
            fontSize: "13px",
            color: "#1d1815",
            overflowWrap: "anywhere",
          }}
        >
          <strong>{activeStage.stage}</strong>{" "}
          <span style={{ color: "#635c53" }}>({activeStage.status})</span> —{" "}
          {activeStage.summary}
        </div>
      )}

      <div
        aria-label="Stage workspace deep links"
        style={{
          marginTop: "12px",
          paddingTop: "10px",
          borderTop: "1px solid #c9c0b1",
          display: "flex",
          flexWrap: "wrap",
          gap: "8px",
          alignItems: "center",
          fontSize: "12px",
        }}
      >
        <span style={{ color: "#635c53", fontWeight: 600 }}>
          Inspect stage surfaces:
        </span>
        {FALLBACK_STAGE_LINKS.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            style={{
              padding: "3px 8px",
              border: "1px solid #c9c0b1",
              background: "#f7f4ee",
              color: "#1d1815",
              textDecoration: "none",
              fontFamily:
                '"Barlow Condensed", "Arial Narrow", Arial, sans-serif',
              fontWeight: 700,
              letterSpacing: "0.06em",
              textTransform: "uppercase",
            }}
          >
            {item.linkLabel} →
          </Link>
        ))}
      </div>
    </div>
  );
}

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
      stroke: "var(--ink)",
      badgeFill: "var(--ink)",
      badgeText: "var(--paper)",
      nodeFill: "var(--paper)",
      shortStatus: "PASSED",
    };
  }
  if (status === "HALTED_GOVERNANCE_GATE") {
    return {
      stroke: "var(--rust)",
      badgeFill: "var(--rust)",
      badgeText: "var(--paper)",
      nodeFill: "var(--rust-wash)",
      shortStatus: "HALTED",
    };
  }
  if (status === "SKIPPED_UPSTREAM_HALT") {
    return {
      stroke: "var(--line)",
      badgeFill: "var(--line)",
      badgeText: "var(--ink)",
      nodeFill: "var(--card)",
      shortStatus: "SKIPPED",
    };
  }
  if (status === "BOUNDARY_NOT_RUN" || status === "NOT_RUN") {
    return {
      stroke: "var(--mute)",
      badgeFill: "var(--mute)",
      badgeText: "var(--paper)",
      nodeFill: "var(--paper)",
      shortStatus: "NOT RUN",
    };
  }
  return {
    stroke: "var(--mute)",
    badgeFill: "var(--mute)",
    badgeText: "var(--paper)",
    nodeFill: "var(--paper)",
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
          6-Stage Governance DAG
        </strong>
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: "10px",
            fontSize: "12px",
            color: "var(--mute)",
          }}
        >
          <span>
            <span style={{ color: "var(--ink)", fontWeight: 700 }}>■</span> Passed
          </span>
          <span>
            <span style={{ color: "var(--rust)", fontWeight: 700 }}>■</span> Halted
          </span>
          <span>
            <span style={{ color: "var(--line)", fontWeight: 700 }}>■</span> Skipped
          </span>
          <span>
            <span style={{ color: "var(--mute)", fontWeight: 700 }}>■</span>{" "}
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
            <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--ink)" />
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
            <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--rust)" />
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
            <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--line)" />
          </marker>
        </defs>

        {stages.map((stage, idx) => {
          const x = startX + idx * (nodeWidth + gap);
          const nextStage = stages[idx + 1];
          const palette = statusPalette(stage.status);
          const meta = stageMeta(stage.stage, idx);
          const isSelected = selectedIdx === idx;

          let edgeColor = "var(--ink)";
          let markerId = "url(#loop-arrow-pass)";
          if (stage.status === "HALTED_GOVERNANCE_GATE") {
            edgeColor = "var(--rust)";
            markerId = "url(#loop-arrow-halt)";
          } else if (
            stage.status === "SKIPPED_UPSTREAM_HALT" ||
            nextStage?.status === "SKIPPED_UPSTREAM_HALT"
          ) {
            edgeColor = "var(--line)";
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
                    edgeColor === "var(--line)" ? "4 3" : undefined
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
                  stroke={isSelected ? "var(--ink)" : palette.stroke}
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
                  fill="var(--mute)"
                  fontSize="10"
                  fontWeight="700"
                  fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace"
                >
                  STAGE 0{idx + 1}
                </text>

                <text
                  x={x + 10}
                  y={startY + 66}
                  fill="var(--ink)"
                  fontSize="12.5"
                  fontWeight="700"
                  fontFamily="Georgia, serif"
                >
                  {meta.shortLabel}
                </text>

                <text
                  x={x + 10}
                  y={startY + 90}
                  fill="var(--mute)"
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
            background: "var(--sand)",
            borderLeft: `3px solid ${statusPalette(activeStage.status).stroke}`,
            fontSize: "13px",
            color: "var(--ink)",
            overflowWrap: "anywhere",
          }}
        >
          <strong>{activeStage.stage}</strong>{" "}
          <span style={{ color: "var(--mute)" }}>({activeStage.status})</span> —{" "}
          {activeStage.summary}
        </div>
      )}

      <div
        aria-label="Stage workspace deep links"
        style={{
          marginTop: "12px",
          paddingTop: "10px",
          borderTop: "1px solid var(--line)",
          display: "flex",
          flexWrap: "wrap",
          gap: "8px",
          alignItems: "center",
          fontSize: "12px",
        }}
      >
        <span style={{ color: "var(--mute)", fontWeight: 600 }}>
          Inspect stage surfaces:
        </span>
        {FALLBACK_STAGE_LINKS.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            style={{
              padding: "3px 8px",
              border: "1px solid var(--line)",
              background: "var(--paper)",
              color: "var(--ink)",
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

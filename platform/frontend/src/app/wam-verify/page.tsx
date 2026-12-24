"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { CopyHash } from "@/components/CopyHash";
import { ErrorText, Heading, Metric } from "@/components/Shell";

interface RenderCompareFrameInput {
  frame_index: number;
  rendered_psnr_db: number;
  rendered_ssim: number;
  pose_translation_err_cm: number;
  pose_rotation_err_deg: number;
  kv_cache_gb: number;
}

interface RenderCompareRequest {
  frames: RenderCompareFrameInput[];
  kv_budget_gb: number;
  max_pose_cm: number;
  min_psnr_db: number;
  min_ssim: number;
  max_pose_deg: number;
}

interface RenderCompareStepResult {
  frame_index: number;
  photometric_ok: boolean;
  pose_ok: boolean;
  memory_ok: boolean;
  drift_score: number;
  verdict: string;
  fundamental_limit: string;
  breached_checks: string[];
  recommended_action: string;
  metrics: {
    rendered_psnr_db: number;
    rendered_ssim: number;
    pose_translation_err_cm: number;
    pose_rotation_err_deg: number;
    kv_cache_gb: number;
    kv_budget_gb: number;
  };
  thresholds: {
    max_pose_cm: number;
    max_pose_deg: number;
    min_psnr_db: number;
    min_ssim: number;
    kv_budget_gb: number;
  };
  source_citation: string;
  hardware_validated: boolean;
  claims_allowed: boolean;
  review_status: string;
}

interface RenderCompareResponse {
  verification_id: string;
  sha256: string;
  summary_sha256: string;
  total_frames: number;
  anytime_renderable_steps: number;
  first_drift_frame: number | null;
  first_vram_breach_frame: number | null;
  peak_kv_gb: number;
  max_drift_score: number;
  kv_budget_gb: number;
  stream_verdict: string;
  steps: RenderCompareStepResult[];
  source_citation: string;
  hardware_validated: boolean;
  claims_allowed: boolean;
  review_status: string;
}

interface WamGateRequest {
  model_id: string;
  expert_pruned_at_export: boolean;
  teacher_type: string;
  backbone_latency_ms: number;
  expert_tax_ms: number;
  control_budget_ms: number;
  navhard_epdms_clean: number;
  navhard_epdms_corrupted: number;
  min_corrupted_retention_ratio: number;
  render_compare_verdict: string;
}

interface WamGateResponse {
  gate_id: string;
  sha256: string;
  gate_sha256: string;
  model_id: string;
  teacher_type: string;
  expert_pruned_at_export: boolean;
  render_compare_verdict: string;
  total_planning_latency_ms: number;
  corrupted_retention_ratio: number;
  pruning_ok: boolean;
  latency_ok: boolean;
  corruption_ok: boolean;
  runtime_geometry_ok: boolean;
  verdict: string;
  fundamental_limit: string;
  breached_checks: string[];
  recommended_action: string;
  metrics: {
    backbone_latency_ms: number;
    expert_tax_ms: number;
    control_budget_ms: number;
    navhard_epdms_clean: number;
    navhard_epdms_corrupted: number;
    min_corrupted_retention_ratio: number;
  };
  source_citations: string[];
  hardware_validated: boolean;
  claims_allowed: boolean;
  review_status: string;
}

type RcPresetKey = "healthy" | "pose_drift" | "kv_breach";
type WamPresetKey = "pruned" | "unpruned";

const RC_PRESETS: Record<
  RcPresetKey,
  {
    label: string;
    testId: string;
    description: string;
    payload: RenderCompareRequest;
  }
> = {
  healthy: {
    label: "Healthy Online Stream (6 frames, <12 GiB KV)",
    testId: "preset-healthy-stream",
    description:
      "Closed-loop 3D Gaussian stream staying above 19.5 dB PSNR, under 5 cm pose error, and below the 12 GiB KV budget.",
    payload: {
      kv_budget_gb: 12.0,
      max_pose_cm: 5.0,
      min_psnr_db: 19.5,
      min_ssim: 0.7,
      max_pose_deg: 5.0,
      frames: [
        {
          frame_index: 0,
          rendered_psnr_db: 24.8,
          rendered_ssim: 0.86,
          pose_translation_err_cm: 1.1,
          pose_rotation_err_deg: 0.6,
          kv_cache_gb: 5.2,
        },
        {
          frame_index: 1,
          rendered_psnr_db: 24.4,
          rendered_ssim: 0.85,
          pose_translation_err_cm: 1.4,
          pose_rotation_err_deg: 0.8,
          kv_cache_gb: 6.5,
        },
        {
          frame_index: 2,
          rendered_psnr_db: 23.9,
          rendered_ssim: 0.84,
          pose_translation_err_cm: 1.8,
          pose_rotation_err_deg: 1.1,
          kv_cache_gb: 7.8,
        },
        {
          frame_index: 3,
          rendered_psnr_db: 23.5,
          rendered_ssim: 0.82,
          pose_translation_err_cm: 2.1,
          pose_rotation_err_deg: 1.3,
          kv_cache_gb: 9.1,
        },
        {
          frame_index: 4,
          rendered_psnr_db: 23.2,
          rendered_ssim: 0.81,
          pose_translation_err_cm: 2.4,
          pose_rotation_err_deg: 1.5,
          kv_cache_gb: 10.2,
        },
        {
          frame_index: 5,
          rendered_psnr_db: 22.9,
          rendered_ssim: 0.8,
          pose_translation_err_cm: 2.7,
          pose_rotation_err_deg: 1.6,
          kv_cache_gb: 11.1,
        },
      ],
    },
  },
  pose_drift: {
    label: "Pose Drift Breach (Frame #3)",
    testId: "preset-pose-drift",
    description:
      "Open-loop camera pose diverges at Frame #3 (8.9 cm translation error, 17.2 dB PSNR), triggering DRIFT_HALT_ROLLOUT.",
    payload: {
      kv_budget_gb: 12.0,
      max_pose_cm: 5.0,
      min_psnr_db: 19.5,
      min_ssim: 0.7,
      max_pose_deg: 5.0,
      frames: [
        {
          frame_index: 0,
          rendered_psnr_db: 24.6,
          rendered_ssim: 0.85,
          pose_translation_err_cm: 1.2,
          pose_rotation_err_deg: 0.7,
          kv_cache_gb: 5.4,
        },
        {
          frame_index: 1,
          rendered_psnr_db: 23.8,
          rendered_ssim: 0.83,
          pose_translation_err_cm: 2.1,
          pose_rotation_err_deg: 1.2,
          kv_cache_gb: 6.8,
        },
        {
          frame_index: 2,
          rendered_psnr_db: 22.1,
          rendered_ssim: 0.79,
          pose_translation_err_cm: 3.6,
          pose_rotation_err_deg: 2.2,
          kv_cache_gb: 8.1,
        },
        {
          frame_index: 3,
          rendered_psnr_db: 17.2,
          rendered_ssim: 0.61,
          pose_translation_err_cm: 8.9,
          pose_rotation_err_deg: 7.4,
          kv_cache_gb: 9.4,
        },
        {
          frame_index: 4,
          rendered_psnr_db: 16.4,
          rendered_ssim: 0.58,
          pose_translation_err_cm: 10.4,
          pose_rotation_err_deg: 8.8,
          kv_cache_gb: 10.1,
        },
        {
          frame_index: 5,
          rendered_psnr_db: 15.9,
          rendered_ssim: 0.55,
          pose_translation_err_cm: 11.8,
          pose_rotation_err_deg: 9.5,
          kv_cache_gb: 10.8,
        },
      ],
    },
  },
  kv_breach: {
    label: "KV-Cache >12 GiB Breach",
    testId: "preset-kv-breach",
    description:
      "Photometric and pose bounds hold, but uncompacted causal KV chunks exceed the 12.0 GiB ceiling at Frame #4.",
    payload: {
      kv_budget_gb: 12.0,
      max_pose_cm: 5.0,
      min_psnr_db: 19.5,
      min_ssim: 0.7,
      max_pose_deg: 5.0,
      frames: [
        {
          frame_index: 0,
          rendered_psnr_db: 24.5,
          rendered_ssim: 0.85,
          pose_translation_err_cm: 1.1,
          pose_rotation_err_deg: 0.6,
          kv_cache_gb: 6.2,
        },
        {
          frame_index: 1,
          rendered_psnr_db: 24.1,
          rendered_ssim: 0.84,
          pose_translation_err_cm: 1.5,
          pose_rotation_err_deg: 0.9,
          kv_cache_gb: 8.0,
        },
        {
          frame_index: 2,
          rendered_psnr_db: 23.7,
          rendered_ssim: 0.83,
          pose_translation_err_cm: 1.9,
          pose_rotation_err_deg: 1.1,
          kv_cache_gb: 9.8,
        },
        {
          frame_index: 3,
          rendered_psnr_db: 23.3,
          rendered_ssim: 0.82,
          pose_translation_err_cm: 2.2,
          pose_rotation_err_deg: 1.3,
          kv_cache_gb: 11.4,
        },
        {
          frame_index: 4,
          rendered_psnr_db: 22.9,
          rendered_ssim: 0.81,
          pose_translation_err_cm: 2.5,
          pose_rotation_err_deg: 1.5,
          kv_cache_gb: 13.2,
        },
        {
          frame_index: 5,
          rendered_psnr_db: 22.6,
          rendered_ssim: 0.8,
          pose_translation_err_cm: 2.8,
          pose_rotation_err_deg: 1.7,
          kv_cache_gb: 14.8,
        },
      ],
    },
  },
};

const WAM_PRESETS: Record<
  WamPresetKey,
  {
    label: string;
    testId: string;
    description: string;
    payload: Omit<WamGateRequest, "render_compare_verdict">;
  }
> = {
  pruned: {
    label: "Pruned DINOv3 Expert (0 ms tax, 43.9 -> 40.5 EPDMS)",
    testId: "preset-wam-pruned",
    description:
      "Training-only DINOv3 perception expert stripped at export: 0 ms inference tax and 92.3% NavHard corrupted retention.",
    payload: {
      model_id: "DriveMoT_DINOv3_Pruned_v1",
      expert_pruned_at_export: true,
      teacher_type: "DINOv3_visual_expert",
      backbone_latency_ms: 42.0,
      expert_tax_ms: 0.0,
      control_budget_ms: 100.0,
      navhard_epdms_clean: 43.9,
      navhard_epdms_corrupted: 40.5,
      min_corrupted_retention_ratio: 0.85,
    },
  },
  unpruned: {
    label: "Unpruned Visual Expert (+32 ms tax)",
    testId: "preset-wam-unpruned",
    description:
      "Exported graph still retains the training-only DINOv3 visual teacher branch, adding +32 ms inference tax per tick.",
    payload: {
      model_id: "DriveMoT_DINOv3_Unpruned_v1",
      expert_pruned_at_export: false,
      teacher_type: "DINOv3_visual_expert",
      backbone_latency_ms: 42.0,
      expert_tax_ms: 32.0,
      control_budget_ms: 100.0,
      navhard_epdms_clean: 43.9,
      navhard_epdms_corrupted: 40.5,
      min_corrupted_retention_ratio: 0.85,
    },
  },
};

function verdictTone(verdict: string): {
  bg: string;
  fg: string;
  border: string;
} {
  if (verdict.startsWith("PASS_")) {
    return { bg: "var(--sand)", fg: "var(--ink)", border: "var(--ink)" };
  }
  if (verdict === "VRAM_BUDGET_BREACH") {
    return { bg: "var(--sand)", fg: "var(--mute)", border: "var(--mute)" };
  }
  return { bg: "var(--rust-wash)", fg: "var(--rust)", border: "var(--rust)" };
}

function TimelineSvg({ data }: { data: RenderCompareResponse }) {
  const steps = data.steps;
  const width = 640;
  const height = 224;
  const padL = 50;
  const padR = 50;
  const padT = 22;
  const padB = 34;
  const innerW = width - padL - padR;
  const innerH = height - padT - padB;

  const psnrMin = 14;
  const psnrMax = 28;
  const poseMin = 0;
  const poseMax = 14;

  const minPsnrThresh = steps[0]?.thresholds.min_psnr_db ?? 19.5;
  const maxPoseThresh = steps[0]?.thresholds.max_pose_cm ?? 5.0;

  const xFor = (i: number) =>
    steps.length <= 1
      ? padL + innerW / 2
      : padL + (i / (steps.length - 1)) * innerW;
  const yPsnr = (v: number) => {
    const clamped = Math.max(psnrMin, Math.min(psnrMax, v));
    return padT + innerH - ((clamped - psnrMin) / (psnrMax - psnrMin)) * innerH;
  };
  const yPose = (v: number) => {
    const clamped = Math.max(poseMin, Math.min(poseMax, v));
    return padT + innerH - ((clamped - poseMin) / (poseMax - poseMin)) * innerH;
  };

  const psnrPoints = steps
    .map((s, i) => `${xFor(i).toFixed(1)},${yPsnr(s.metrics.rendered_psnr_db).toFixed(1)}`)
    .join(" ");
  const posePoints = steps
    .map(
      (s, i) =>
        `${xFor(i).toFixed(1)},${yPose(s.metrics.pose_translation_err_cm).toFixed(1)}`,
    )
    .join(" ");

  const psnrThreshY = yPsnr(minPsnrThresh);
  const poseThreshY = yPose(maxPoseThresh);

  return (
    <div style={{ marginTop: 12 }}>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 10,
          marginBottom: 6,
        }}
      >
        <small style={{ color: "var(--muted)" }}>
          Multi-Frame PSNR (dB) &amp; Pose-Drift (cm) Timeline
        </small>
        <div
          style={{
            display: "flex",
            gap: 14,
            flexWrap: "wrap",
            fontSize: 12,
            color: "var(--muted)",
          }}
        >
          <span>
            <span
              style={{
                display: "inline-block",
                width: 10,
                height: 3,
                background: "var(--ink)",
                verticalAlign: "middle",
                marginRight: 5,
              }}
            />
            PSNR dB (floor {minPsnrThresh})
          </span>
          <span>
            <span
              style={{
                display: "inline-block",
                width: 10,
                height: 3,
                background: "var(--rust)",
                verticalAlign: "middle",
                marginRight: 5,
              }}
            />
            Pose err cm (cap {maxPoseThresh})
          </span>
        </div>
      </div>

      <svg
        data-testid="rc-timeline-svg"
        viewBox={`0 0 ${width} ${height}`}
        width="100%"
        role="img"
        aria-label="Multi-frame PSNR and pose translation error timeline"
        style={{
          display: "block",
          width: "100%",
          height: "auto",
          background: "var(--card)",
          border: "1px solid var(--rule)",
          borderRadius: 2,
        }}
      >
        {/* Horizontal guide lines */}
        {[0, 0.25, 0.5, 0.75, 1].map((t) => {
          const y = padT + t * innerH;
          const psnrTick = (psnrMax - t * (psnrMax - psnrMin)).toFixed(0);
          const poseTick = (poseMax - t * (poseMax - poseMin)).toFixed(0);
          return (
            <g key={t}>
              <line
                x1={padL}
                y1={y}
                x2={width - padR}
                y2={y}
                stroke="var(--sand)"
                strokeWidth="1"
              />
              <text
                x={padL - 8}
                y={y + 4}
                textAnchor="end"
                fontSize="10"
                fill="var(--ink)"
              >
                {psnrTick}
              </text>
              <text
                x={width - padR + 8}
                y={y + 4}
                textAnchor="start"
                fontSize="10"
                fill="var(--rust)"
              >
                {poseTick}
              </text>
            </g>
          );
        })}

        {/* Axis titles */}
        <text
          x={padL - 8}
          y={13}
          textAnchor="end"
          fontSize="9"
          fontWeight="700"
          fill="var(--ink)"
        >
          PSNR dB
        </text>
        <text
          x={width - padR + 8}
          y={13}
          textAnchor="start"
          fontSize="9"
          fontWeight="700"
          fill="var(--rust)"
        >
          POSE cm
        </text>

        {/* Threshold dashed lines */}
        <line
          x1={padL}
          y1={psnrThreshY}
          x2={width - padR}
          y2={psnrThreshY}
          stroke="var(--ink)"
          strokeWidth="1.25"
          strokeDasharray="5 4"
          opacity="0.75"
        />
        <line
          x1={padL}
          y1={poseThreshY}
          x2={width - padR}
          y2={poseThreshY}
          stroke="var(--rust)"
          strokeWidth="1.25"
          strokeDasharray="5 4"
          opacity="0.75"
        />

        {/* Polylines */}
        <polyline
          fill="none"
          stroke="var(--ink)"
          strokeWidth="2.4"
          points={psnrPoints}
        />
        <polyline
          fill="none"
          stroke="var(--rust)"
          strokeWidth="2.4"
          points={posePoints}
        />

        {/* Data points & X-axis labels */}
        {steps.map((step, i) => {
          const cx = xFor(i);
          const cyPsnr = yPsnr(step.metrics.rendered_psnr_db);
          const cyPose = yPose(step.metrics.pose_translation_err_cm);
          const isDrift = step.verdict === "DRIFT_HALT_ROLLOUT";
          const isVram = step.verdict === "VRAM_BUDGET_BREACH";
          return (
            <g key={step.frame_index}>
              {isDrift && (
                <rect
                  x={cx - 14}
                  y={padT}
                  width={28}
                  height={innerH}
                  fill="var(--rust)"
                  opacity="0.1"
                />
              )}
              {isVram && (
                <rect
                  x={cx - 14}
                  y={padT}
                  width={28}
                  height={innerH}
                  fill="var(--mute)"
                  opacity="0.1"
                />
              )}
              <circle
                cx={cx}
                cy={cyPsnr}
                r={step.photometric_ok ? 4 : 5.5}
                fill={step.photometric_ok ? "var(--ink)" : "var(--rust)"}
                stroke="var(--card)"
                strokeWidth="1.5"
              />
              <circle
                cx={cx}
                cy={cyPose}
                r={step.pose_ok ? 4 : 5.5}
                fill={step.pose_ok ? "var(--rust)" : "var(--rust)"}
                stroke="var(--card)"
                strokeWidth="1.5"
              />
              <text
                x={cx}
                y={height - 12}
                textAnchor="middle"
                fontSize="11"
                fontWeight={isDrift || isVram ? "700" : "400"}
                fill={isDrift ? "var(--rust)" : isVram ? "var(--mute)" : "var(--mute)"}
              >
                F{step.frame_index}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

function KvBudgetBar({ data }: { data: RenderCompareResponse }) {
  const budget = data.kv_budget_gb;
  const peak = data.peak_kv_gb;
  const scaleMax = Math.max(budget * 1.35, peak * 1.1, 16);
  const peakPct = Math.min(100, (peak / scaleMax) * 100);
  const budgetPct = Math.min(100, (budget / scaleMax) * 100);
  const breached = peak > budget;

  return (
    <div
      data-testid="rc-kv-budget-bar"
      style={{
        marginTop: 14,
        padding: "12px 14px",
        background: "var(--card)",
        border: "1px solid var(--rule)",
        borderRadius: 2,
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "baseline",
          gap: 10,
          flexWrap: "wrap",
          marginBottom: 8,
        }}
      >
        <small style={{ color: "var(--muted)" }}>
          KV-Cache Peak vs {budget.toFixed(1)} GiB Budget
        </small>
        <span
          className="mono"
          style={{
            fontWeight: 700,
            color: breached ? "var(--rust)" : "var(--ink)",
          }}
        >
          {peak.toFixed(2)} GiB / {budget.toFixed(1)} GiB{" "}
          {breached ? "(BREACH)" : "(WITHIN BUDGET)"}
        </span>
      </div>
      <div
        style={{
          position: "relative",
          height: 16,
          background: "var(--sand)",
          borderRadius: 2,
          overflow: "hidden",
        }}
      >
        <div
          style={{
            width: `${peakPct.toFixed(1)}%`,
            height: "100%",
            background: breached ? "var(--rust)" : "var(--ink)",
            transition: "width 180ms ease",
          }}
        />
        <div
          title={`Budget cap: ${budget.toFixed(1)} GiB`}
          style={{
            position: "absolute",
            left: `${budgetPct.toFixed(1)}%`,
            top: 0,
            bottom: 0,
            width: 2,
            background: "var(--ink)",
          }}
        />
      </div>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          fontSize: 11,
          color: "var(--muted)",
          marginTop: 5,
        }}
      >
        <span>0 GiB</span>
        <span>Cap: {budget.toFixed(1)} GiB</span>
        <span>{scaleMax.toFixed(1)} GiB</span>
      </div>
    </div>
  );
}

function EpistemicStrip({
  hardwareValidated,
  claimsAllowed,
  reviewStatus,
}: {
  hardwareValidated: boolean;
  claimsAllowed: boolean;
  reviewStatus: string;
}) {
  return (
    <div
      style={{
        display: "flex",
        flexWrap: "wrap",
        gap: 8,
        marginTop: 12,
      }}
    >
      <span
        className="mono"
        style={{
          padding: "3px 8px",
          background: "var(--sand)",
          border: "1px solid var(--rule)",
          fontSize: 11,
        }}
      >
        hardware_validated: {String(hardwareValidated)}
      </span>
      <span
        className="mono"
        style={{
          padding: "3px 8px",
          background: "var(--sand)",
          border: "1px solid var(--rule)",
          fontSize: 11,
        }}
      >
        claims_allowed: {String(claimsAllowed)}
      </span>
      <span
        className="mono"
        style={{
          padding: "3px 8px",
          background: "var(--sand)",
          border: "1px solid var(--rule)",
          fontSize: 11,
        }}
      >
        review_status: {reviewStatus}
      </span>
    </div>
  );
}

export default function WamVerifyPage() {
  const [rcPreset, setRcPreset] = useState<RcPresetKey>("healthy");
  const [rcData, setRcData] = useState<RenderCompareResponse | null>(null);
  const [rcBusy, setRcBusy] = useState(false);
  const [rcError, setRcError] = useState("");

  const [wamPreset, setWamPreset] = useState<WamPresetKey>("pruned");
  const [wamData, setWamData] = useState<WamGateResponse | null>(null);
  const [wamBusy, setWamBusy] = useState(false);
  const [wamError, setWamError] = useState("");

  const rcSeqRef = useRef(0);
  const wamSeqRef = useRef(0);
  const wamPresetRef = useRef<WamPresetKey>("pruned");
  const rcVerdictRef = useRef<string>("PASS_ONLINE_CONSISTENCY");

  const runWamGate = useCallback(
    async (presetKey: WamPresetKey, coupledVerdict: string) => {
      const seq = ++wamSeqRef.current;
      wamPresetRef.current = presetKey;
      setWamPreset(presetKey);
      setWamBusy(true);
      setWamError("");
      try {
        const res = await api<WamGateResponse>("/verification/wam-gate", {
          ...WAM_PRESETS[presetKey].payload,
          render_compare_verdict: coupledVerdict,
        });
        if (seq === wamSeqRef.current) {
          setWamData(res);
        }
      } catch (err) {
        if (seq === wamSeqRef.current) {
          setWamError(err instanceof Error ? err.message : String(err));
        }
      } finally {
        if (seq === wamSeqRef.current) {
          setWamBusy(false);
        }
      }
    },
    [],
  );

  const runRenderCompare = useCallback(
    async (presetKey: RcPresetKey) => {
      const seq = ++rcSeqRef.current;
      setRcPreset(presetKey);
      setRcBusy(true);
      setRcError("");
      try {
        const res = await api<RenderCompareResponse>(
          "/verification/render-compare",
          RC_PRESETS[presetKey].payload,
        );
        if (seq === rcSeqRef.current) {
          setRcData(res);
          rcVerdictRef.current = res.stream_verdict;
          await runWamGate(wamPresetRef.current, res.stream_verdict);
        }
      } catch (err) {
        if (seq === rcSeqRef.current) {
          setRcError(err instanceof Error ? err.message : String(err));
        }
      } finally {
        if (seq === rcSeqRef.current) {
          setRcBusy(false);
        }
      }
    },
    [runWamGate],
  );

  useEffect(() => {
    void runRenderCompare("healthy");
  }, [runRenderCompare]);

  const rcTone = rcData ? verdictTone(rcData.stream_verdict) : null;
  const wamTone = wamData ? verdictTone(wamData.verdict) : null;

  const invariants = wamData
    ? [
        {
          name: "Pruning",
          ok: wamData.pruning_ok,
          detail: wamData.expert_pruned_at_export
            ? `Stripped at export (${wamData.metrics.expert_tax_ms.toFixed(1)} ms tax)`
            : `Unpruned teacher (+${wamData.metrics.expert_tax_ms.toFixed(1)} ms tax)`,
        },
        {
          name: "Control Latency",
          ok: wamData.latency_ok,
          detail: `${wamData.total_planning_latency_ms.toFixed(1)} ms / ${wamData.metrics.control_budget_ms.toFixed(1)} ms cap`,
        },
        {
          name: "Corruption Retention",
          ok: wamData.corruption_ok,
          detail: `${(wamData.corrupted_retention_ratio * 100).toFixed(1)}% (${wamData.metrics.navhard_epdms_clean} -> ${wamData.metrics.navhard_epdms_corrupted})`,
        },
        {
          name: "Runtime Geometry",
          ok: wamData.runtime_geometry_ok,
          detail: wamData.render_compare_verdict,
        },
      ]
    : [];

  return (
    <>
      <Heading
        section="Product B / Verification"
        title="Online WAM & Render-and-Compare Console"
      >
        Closed-loop geometric consistency verification (ReCoSplat,
        arXiv:2603.09968) coupled directly into the DriveMoT WAM expert-pruning
        and corruption-robustness deployment gate (arXiv:2612.12541).
      </Heading>

      {/* Panel A: ReCoSplat Online Render-and-Compare Stream Verifier */}
      <section className="panel" aria-labelledby="panel-a-title">
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "flex-start",
            flexWrap: "wrap",
            gap: 12,
          }}
        >
          <div>
            <span className="eyebrow">
              Panel A · ReCoSplat (arXiv:2603.09968)
            </span>
            <h2 id="panel-a-title" style={{ marginTop: 4, marginBottom: 4 }}>
              Online Render-and-Compare Stream Verifier
            </h2>
            <p className="muted" style={{ margin: 0, maxWidth: 680 }}>
              {RC_PRESETS[rcPreset].description}
            </p>
          </div>

          {rcData && rcTone && (
            <span
              data-testid="rc-stream-verdict"
              className="mono"
              style={{
                padding: "6px 12px",
                fontWeight: 700,
                fontSize: 12,
                background: rcTone.bg,
                color: rcTone.fg,
                border: `1px solid ${rcTone.border}`,
                borderRadius: 2,
                whiteSpace: "nowrap",
              }}
            >
              {rcData.stream_verdict}
            </span>
          )}
        </div>

        <div className="tools" style={{ marginTop: 14 }}>
          {(Object.keys(RC_PRESETS) as RcPresetKey[]).map((key) => {
            const preset = RC_PRESETS[key];
            const active = rcPreset === key;
            return (
              <button
                key={key}
                type="button"
                data-testid={preset.testId}
                className={active ? "accent" : undefined}
                disabled={rcBusy}
                onClick={() => void runRenderCompare(key)}
              >
                {preset.label}
              </button>
            );
          })}
        </div>

        <ErrorText value={rcError} />

        {rcData && (
          <>
            <div className="metrics" style={{ marginTop: 14 }}>
              <Metric
                label="Anytime renderable"
                value={`${rcData.anytime_renderable_steps} / ${rcData.total_frames}`}
              />
              <Metric
                label="Peak KV cache"
                value={`${rcData.peak_kv_gb.toFixed(2)} GiB`}
              />
              <Metric
                label="Max drift score"
                value={rcData.max_drift_score.toFixed(4)}
              />
              <Metric
                label="First breach frame"
                value={
                  rcData.first_drift_frame !== null
                    ? `Drift @ F${rcData.first_drift_frame}`
                    : rcData.first_vram_breach_frame !== null
                      ? `VRAM @ F${rcData.first_vram_breach_frame}`
                      : "None"
                }
              />
            </div>

            <TimelineSvg data={rcData} />
            <KvBudgetBar data={rcData} />

            <div className="tablewrap" style={{ marginTop: 14 }}>
              <table>
                <thead>
                  <tr>
                    <th>Frame</th>
                    <th>PSNR (dB)</th>
                    <th>SSIM</th>
                    <th>Pose (cm / deg)</th>
                    <th>KV (GiB)</th>
                    <th>Drift</th>
                    <th>Verdict</th>
                  </tr>
                </thead>
                <tbody>
                  {rcData.steps.map((step) => (
                    <tr key={step.frame_index}>
                      <td className="mono">F{step.frame_index}</td>
                      <td className={step.photometric_ok ? "good" : "bad"}>
                        {step.metrics.rendered_psnr_db.toFixed(1)}
                      </td>
                      <td className={step.photometric_ok ? "good" : "bad"}>
                        {step.metrics.rendered_ssim.toFixed(2)}
                      </td>
                      <td className={step.pose_ok ? "good" : "bad"}>
                        {step.metrics.pose_translation_err_cm.toFixed(1)} cm /{" "}
                        {step.metrics.pose_rotation_err_deg.toFixed(1)}°
                      </td>
                      <td className={step.memory_ok ? "good" : "bad"}>
                        {step.metrics.kv_cache_gb.toFixed(1)}
                      </td>
                      <td className="mono">{step.drift_score.toFixed(3)}</td>
                      <td className="mono">{step.verdict}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div style={{ marginTop: 12 }}>
              <CopyHash
                hash={rcData.summary_sha256}
                label="summary_sha256"
                testId="rc-summary-sha256"
                truncate
              />
            </div>

            <EpistemicStrip
              hardwareValidated={rcData.hardware_validated}
              claimsAllowed={rcData.claims_allowed}
              reviewStatus={rcData.review_status}
            />
          </>
        )}
      </section>

      {/* Panel B: DriveMoT WAM Expert-Pruning & Corruption-Robustness Gate */}
      <section
        className="panel"
        style={{ marginTop: 22 }}
        aria-labelledby="panel-b-title"
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "flex-start",
            flexWrap: "wrap",
            gap: 12,
          }}
        >
          <div>
            <span className="eyebrow">
              Panel B · DriveMoT WAM Gate (arXiv:2612.12541)
            </span>
            <h2 id="panel-b-title" style={{ marginTop: 4, marginBottom: 4 }}>
              Expert-Pruning &amp; Corruption-Robustness Deployment Gate
            </h2>
            <p className="muted" style={{ margin: 0, maxWidth: 680 }}>
              {WAM_PRESETS[wamPreset].description}
            </p>
          </div>

          {wamData && wamTone && (
            <span
              data-testid="wam-gate-verdict"
              className="mono"
              style={{
                padding: "6px 12px",
                fontWeight: 700,
                fontSize: 12,
                background: wamTone.bg,
                color: wamTone.fg,
                border: `1px solid ${wamTone.border}`,
                borderRadius: 2,
                whiteSpace: "nowrap",
              }}
            >
              {wamData.verdict}
            </span>
          )}
        </div>

        <p style={{ fontSize: 13, color: "var(--muted)", marginTop: 10 }}>
          Coupled Panel A verdict:{" "}
          <strong className="mono" data-testid="wam-coupled-rc-verdict">
            {rcData?.stream_verdict ?? rcVerdictRef.current}
          </strong>
        </p>

        <div className="tools" style={{ marginTop: 10 }}>
          {(Object.keys(WAM_PRESETS) as WamPresetKey[]).map((key) => {
            const preset = WAM_PRESETS[key];
            const active = wamPreset === key;
            return (
              <button
                key={key}
                type="button"
                data-testid={preset.testId}
                className={active ? "accent" : undefined}
                disabled={wamBusy}
                onClick={() =>
                  void runWamGate(
                    key,
                    rcData?.stream_verdict ?? rcVerdictRef.current,
                  )
                }
              >
                {preset.label}
              </button>
            );
          })}
        </div>

        <ErrorText value={wamError} />

        {wamData && (
          <>
            <div className="metrics" style={{ marginTop: 14 }}>
              <Metric
                label="Total planning latency"
                value={`${wamData.total_planning_latency_ms.toFixed(1)} ms`}
              />
              <Metric
                label="Expert tax"
                value={`${wamData.metrics.expert_tax_ms.toFixed(1)} ms`}
              />
              <Metric
                label="Corrupted retention"
                value={`${(wamData.corrupted_retention_ratio * 100).toFixed(1)}%`}
              />
              <Metric
                label="Fundamental limit"
                value={wamData.fundamental_limit}
              />
            </div>

            <div
              data-testid="wam-invariant-grid"
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
                gap: 12,
                marginTop: 12,
              }}
            >
              {invariants.map((inv) => (
                <div
                  key={inv.name}
                  style={{
                    padding: "12px 14px",
                    background: "var(--card)",
                    border: `1px solid ${inv.ok ? "var(--ink)" : "var(--rust)"}`,
                    borderLeftWidth: 4,
                    borderRadius: 2,
                  }}
                >
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 8,
                    }}
                  >
                    <small style={{ color: "var(--muted)" }}>{inv.name}</small>
                    <span
                      className={`mono ${inv.ok ? "good" : "bad"}`}
                      style={{ fontWeight: 700 }}
                    >
                      {inv.ok ? "PASS" : "FAIL"}
                    </span>
                  </div>
                  <p
                    className="mono"
                    style={{ margin: "6px 0 0", fontSize: 12 }}
                  >
                    {inv.detail}
                  </p>
                </div>
              ))}
            </div>

            <div
              data-testid="wam-recommended-action"
              style={{
                marginTop: 14,
                padding: "12px 14px",
                background: "var(--card)",
                border: "1px solid var(--rule)",
                borderLeft: `3px solid ${wamData.verdict === "PASS_WAM_DEPLOYMENT_GATE" ? "var(--ink)" : "var(--rust)"}`,
              }}
            >
              <small style={{ color: "var(--muted)", display: "block" }}>
                Recommended action
              </small>
              <p style={{ margin: "4px 0 0" }}>{wamData.recommended_action}</p>
            </div>

            <div style={{ marginTop: 12 }}>
              <CopyHash
                hash={wamData.gate_sha256}
                label="gate_sha256"
                testId="wam-gate-sha256"
                truncate
              />
            </div>

            <EpistemicStrip
              hardwareValidated={wamData.hardware_validated}
              claimsAllowed={wamData.claims_allowed}
              reviewStatus={wamData.review_status}
            />
          </>
        )}
      </section>
    </>
  );
}

"use client";
import { useState } from "react";
import { ErrorText, Heading, Metric } from "@/components/Shell";
import { api } from "@/lib/api";

type TargetFramework = "cosmo_small_wam" | "isaac_lab";
type PrimaryFault =
  | "perception_shift"
  | "dynamics_shift"
  | "horizon_drift"
  | "nominal";

interface EpisodeRef {
  episode_id: string;
  source_episode_hash: string;
}

interface RetrainCompileRequest {
  target_framework: TargetFramework;
  primary_fault: PrimaryFault;
  site: string;
  task_family: string;
  train_episodes: EpisodeRef[];
  val_episodes: EpisodeRef[];
  base_checkpoint_ref: string;
}

interface RetrainCompileResponse {
  recipe_id: string;
  schema_version: string;
  target_framework: TargetFramework;
  primary_fault: PrimaryFault;
  site: string;
  task_family: string;
  base_checkpoint_ref: string;
  unique_train_demos: number;
  recommended_steps: number;
  lineage_passed: boolean;
  config_patch: Record<string, unknown>;
  mandatory_reentry_gates: string[];
  recipe_sha256: string;
  training_executed: boolean;
  epistemic_note: string;
  claims_allowed?: boolean;
  review_status?: string;
}

const CLEAN_TRAIN_EPISODES: EpisodeRef[] = [
  { episode_id: "train-001", source_episode_hash: "ep-train-001" },
  { episode_id: "train-002", source_episode_hash: "ep-train-002" },
  { episode_id: "train-003", source_episode_hash: "ep-train-003" },
  { episode_id: "train-004", source_episode_hash: "ep-train-004" },
];

const CLEAN_VAL_EPISODES: EpisodeRef[] = [
  { episode_id: "val-001", source_episode_hash: "ep-val-001" },
  { episode_id: "val-002", source_episode_hash: "ep-val-002" },
];

const LEAKED_TRAIN_EPISODES: EpisodeRef[] = [
  { episode_id: "train-001", source_episode_hash: "ep-001" },
  { episode_id: "train-002", source_episode_hash: "ep-002" },
];

const LEAKED_VAL_EPISODES: EpisodeRef[] = [
  { episode_id: "val-aug-001", source_episode_hash: "ep-001" },
  { episode_id: "val-003", source_episode_hash: "ep-003" },
];

const DEFAULT_BASE_CHECKPOINT =
  "ghcr.io/mehtama1234/cosmo-small-wam@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

function statusBadgeStyle(tone: "pass" | "warn" | "block"): React.CSSProperties {
  const base: React.CSSProperties = {
    display: "inline-block",
    padding: "4px 10px",
    fontFamily: '"Barlow Condensed", "Arial Narrow", Arial, sans-serif',
    fontWeight: 700,
    letterSpacing: "0.1em",
    fontSize: "12px",
    textTransform: "uppercase",
    overflowWrap: "anywhere",
  };
  if (tone === "pass") {
    return { ...base, background: "var(--ink)", color: "var(--paper)" };
  }
  if (tone === "warn") {
    return { ...base, background: "var(--quiet)", color: "var(--paper)" };
  }
  return {
    ...base,
    background: "var(--ink)",
    color: "var(--rust-wash)",
    border: "1px solid var(--rust)",
  };
}

export default function RetrainRecipeCompilerPage() {
  const [targetFramework, setTargetFramework] =
    useState<TargetFramework>("cosmo_small_wam");
  const [primaryFault, setPrimaryFault] =
    useState<PrimaryFault>("perception_shift");
  const [site, setSite] = useState("cell-alpha");
  const [taskFamily, setTaskFamily] = useState("bin-picking");
  const [baseCheckpointRef, setBaseCheckpointRef] = useState(
    DEFAULT_BASE_CHECKPOINT,
  );

  const [busy, setBusy] = useState(false);
  const [compileError, setCompileError] = useState("");
  const [leakBlocked, setLeakBlocked] = useState("");
  const [recipe, setRecipe] = useState<RetrainCompileResponse | null>(null);

  async function compileCleanRecipe() {
    setBusy(true);
    setCompileError("");
    setLeakBlocked("");
    const payload: RetrainCompileRequest = {
      target_framework: targetFramework,
      primary_fault: primaryFault,
      site: site.trim() || "cell-alpha",
      task_family: taskFamily.trim() || "bin-picking",
      train_episodes: CLEAN_TRAIN_EPISODES,
      val_episodes: CLEAN_VAL_EPISODES,
      base_checkpoint_ref: baseCheckpointRef.trim() || DEFAULT_BASE_CHECKPOINT,
    };
    try {
      const response = await api<RetrainCompileResponse>(
        "/retrain/compile",
        payload,
      );
      setRecipe(response);
    } catch (err) {
      setCompileError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function testAntiLeakGuard() {
    setBusy(true);
    setCompileError("");
    setLeakBlocked("");
    const payload: RetrainCompileRequest = {
      target_framework: targetFramework,
      primary_fault: primaryFault,
      site: site.trim() || "cell-alpha",
      task_family: taskFamily.trim() || "bin-picking",
      train_episodes: LEAKED_TRAIN_EPISODES,
      val_episodes: LEAKED_VAL_EPISODES,
      base_checkpoint_ref: baseCheckpointRef.trim() || DEFAULT_BASE_CHECKPOINT,
    };
    try {
      const response = await api<RetrainCompileResponse>(
        "/retrain/compile",
        payload,
      );
      setRecipe(response);
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setLeakBlocked(message);
    } finally {
      setBusy(false);
    }
  }

  function downloadRecipeJson() {
    if (!recipe) return;
    const blob = new Blob([JSON.stringify(recipe, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `worldos-retrain-recipe-${recipe.recipe_sha256.slice(0, 12)}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  return (
    <>
      <Heading
        section="Drift-to-Retraining"
        title="Drift-to-Retraining Recipe Compiler"
      >
        Compile deterministic, framework-specific retraining patches from
        residual fault attributions while enforcing exp027 train/validation
        split-lineage isolation and exp037/042 proportional step budgets.
      </Heading>

      <div className="alert" role="note" style={{ marginBottom: "18px" }}>
        <strong>Epistemic boundary:</strong> Compiling a recipe never executes
        model training or promotes weights (<code>training_executed: false</code>
        ). Any checkpoint trained from this recipe must pass all mandatory
        re-entry gates before fleet resume.
      </div>

      <section className="panel" aria-label="Retraining recipe parameters">
        <h2>Recipe compiler inputs</h2>
        <p className="muted">
          Configure target framework, diagnosed primary fault, and checkpoint
          lineage for <code>POST /retrain/compile</code>.
        </p>

        <div className="grid2" style={{ marginTop: "14px" }}>
          <label>
            Target framework
            <select
              value={targetFramework}
              onChange={(e) =>
                setTargetFramework(e.target.value as TargetFramework)
              }
            >
              <option value="cosmo_small_wam">cosmo_small_wam</option>
              <option value="isaac_lab">isaac_lab</option>
            </select>
          </label>

          <label>
            Primary fault
            <select
              value={primaryFault}
              onChange={(e) => setPrimaryFault(e.target.value as PrimaryFault)}
            >
              <option value="perception_shift">perception_shift</option>
              <option value="dynamics_shift">dynamics_shift</option>
              <option value="horizon_drift">horizon_drift</option>
              <option value="nominal">nominal</option>
            </select>
          </label>

          <label>
            Site
            <input
              type="text"
              value={site}
              onChange={(e) => setSite(e.target.value)}
              placeholder="cell-alpha"
            />
          </label>

          <label>
            Task family
            <input
              type="text"
              value={taskFamily}
              onChange={(e) => setTaskFamily(e.target.value)}
              placeholder="bin-picking"
            />
          </label>

          <label style={{ gridColumn: "1 / -1" }}>
            Base checkpoint ref
            <input
              type="text"
              value={baseCheckpointRef}
              onChange={(e) => setBaseCheckpointRef(e.target.value)}
              placeholder={DEFAULT_BASE_CHECKPOINT}
            />
          </label>
        </div>

        <div className="tools" style={{ marginTop: "16px" }}>
          <button
            type="button"
            className="accent"
            disabled={busy}
            onClick={() => void compileCleanRecipe()}
          >
            Compile retraining recipe
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void testAntiLeakGuard()}
          >
            Test anti-leak guard (shared episode)
          </button>
        </div>

        {leakBlocked && (
          <div
            role="alert"
            className="alert"
            data-testid="retrain-leak-blocked"
            style={{
              marginTop: "16px",
              borderLeft: "4px solid var(--rust)",
              overflowWrap: "anywhere",
            }}
          >
            <span style={statusBadgeStyle("block")}>HTTP 409 BLOCKED</span>{" "}
            <strong style={{ marginLeft: "6px" }}>Anti-leak guard:</strong>{" "}
            {leakBlocked}
          </div>
        )}

        <ErrorText value={compileError} />
      </section>

      {!recipe && !leakBlocked && (
        <section className="section" aria-label="Recipe output placeholder">
          <p className="muted">
            Compile a clean disjoint split above to generate a deterministic
            retraining recipe, or trigger the anti-leak guard to verify HTTP 409
            enforcement on shared source episodes.
          </p>
        </section>
      )}

      {recipe && (
        <section className="section" aria-label="Compiled retraining recipe">
          <span className="eyebrow">Compiled Recipe &amp; Re-entry Contract</span>
          <h2 style={{ marginTop: "4px" }}>Retraining Recipe Artifact</h2>

          <div className="metrics">
            <Metric
              label="Recommended steps"
              value={
                <span data-testid="retrain-steps">
                  {recipe.recommended_steps}
                </span>
              }
            />
            <Metric
              label="Unique train demos"
              value={recipe.unique_train_demos}
            />
            <Metric
              label="Lineage isolation"
              value={
                <span style={statusBadgeStyle("pass")}>
                  {recipe.lineage_passed ? "PASSED" : "BLOCKED"}
                </span>
              }
            />
            <Metric
              label="Training executed"
              value={
                <span style={statusBadgeStyle("warn")}>
                  {String(recipe.training_executed)}
                </span>
              }
            />
          </div>

          <div className="panel" style={{ marginBottom: "16px" }}>
            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                justifyContent: "space-between",
                alignItems: "center",
                gap: "12px",
              }}
            >
              <div>
                <h3 style={{ margin: 0 }}>Recipe Provenance</h3>
                <p
                  className="muted"
                  style={{ margin: "4px 0 0", overflowWrap: "anywhere" }}
                >
                  Recipe ID:{" "}
                  <code style={{ overflowWrap: "anywhere" }}>
                    {recipe.recipe_id}
                  </code>
                </p>
              </div>
              <button type="button" onClick={downloadRecipeJson}>
                Download recipe JSON
              </button>
            </div>

            <div style={{ marginTop: "12px", overflowWrap: "anywhere" }}>
              <strong>Recipe SHA-256:</strong>{" "}
              <code
                data-testid="retrain-sha256"
                style={{ overflowWrap: "anywhere", wordBreak: "break-all" }}
              >
                {recipe.recipe_sha256}
              </code>
            </div>

            <div style={{ marginTop: "14px" }}>
              <h4 style={{ margin: "0 0 8px" }}>Config Patch</h4>
              <pre
                data-testid="retrain-config-patch"
                style={{
                  margin: 0,
                  padding: "12px",
                  maxWidth: "100%",
                  overflowX: "auto",
                  whiteSpace: "pre-wrap",
                  overflowWrap: "anywhere",
                  background: "rgba(29, 24, 21, 0.06)",
                  border: "1px solid rgba(29, 24, 21, 0.14)",
                  fontSize: "13px",
                }}
              >
                {JSON.stringify(recipe.config_patch, null, 2)}
              </pre>
            </div>

            <div style={{ marginTop: "16px" }}>
              <h4 style={{ margin: "0 0 8px" }}>
                Mandatory Re-entry Gates ({recipe.mandatory_reentry_gates.length}
                )
              </h4>
              <ul
                data-testid="retrain-reentry-gates"
                style={{ margin: 0, paddingLeft: "20px" }}
              >
                {recipe.mandatory_reentry_gates.map((gate) => (
                  <li key={gate} style={{ overflowWrap: "anywhere" }}>
                    <code>{gate}</code>
                  </li>
                ))}
              </ul>
            </div>

            <div
              className="alert"
              role="note"
              style={{ marginTop: "16px", marginBottom: 0 }}
            >
              <strong>Epistemic note:</strong> {recipe.epistemic_note}
            </div>
          </div>
        </section>
      )}
    </>
  );
}

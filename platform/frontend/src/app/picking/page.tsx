"use client";
import ReleaseBenchmark from "@/components/ReleaseBenchmark";
import PickingReplay from "@/components/PickingReplay";
import PickingReference from "@/components/PickingReference";
import { FormEvent, useEffect, useState } from "react";
import { api, base, useAction } from "@/lib/api";
import { Heading, ErrorText } from "@/components/Shell";
type Trial = {
  trial_id: string;
  revision: string;
  role: string;
  setup: string;
  probability: number;
  disposition: null | {status: string; reason: string; operator: string; recorded_at: string};
  observation: null | {
    double_pick: boolean;
    cycle_seconds: number;
    items_lifted: number;
    pick_succeeded?: boolean;
    intervened: boolean;
    physical_run_ref: string;
    forecast_error: number;
    operator: string;
    measured_at: string;
  };
};
type Decision = {
  pilot_action?: string;
  measured_costs: Record<string, {reported: number; total: number | null}>;
  observed_trials: number; seconds_to_latest_measurement: number | null;
  state: "PENDING" | "HOLD" | "RELEASE";
  allowed: number; failures: number; upper: number; completed_pairs: number; total_pairs: number;
  paired?: { counts: Record<string, number>; outcomes: Record<string, string>; loss_limit: number;
    loss_bounds: number[]; success_bounds: number[]; required_successes: number };
  plan: null | { target: string; minutes: number; pairs: number; case_ids: string[]; criterion?: string };
};
type Receipt = { decision_id: string; study_id: string; decision_delay_seconds: number; decision: Decision };
type Board = {
  release_decision?: Decision | null;
  study: {
    study_id: string;
    cell: string;
    site?: string;
    task_family?: string;
    gripper: string;
    forecast_source: string;
    metric: string;
    study_key: string;
    pilot_arm?: {strategy: string; pair_cap: number; max_test_seconds: number};
  };
  frozen_at: string;
  trials: Trial[];
  next_trial: null | {
    trial_id: string;
    setup: string;
    revision: string;
    reason: string;
    gap_per_minute: number;
    minutes: number;
  };
};
type Entry = { study_key: string; artifact: string };
function field(
  label: string,
  name: string,
  type = "text",
  min?: number,
  max?: number,
  step?: string,
) {
  return (
    <label>
      {label}
      <input
        required
        name={name}
        type={type}
        min={min}
        max={max}
        step={step}
        maxLength={180}
      />
    </label>
  );
}
export default function Picking() {
  const [metric, setMetric] = useState("double_pick");
  const [board, setBoard] = useState<Board>(),
    [entries, setEntries] = useState<Entry[]>([]),
    [count, setCount] = useState(1),
    [useRelease, setUseRelease] = useState(false);
  const action = useAction();
  const [receipt, setReceipt] = useState<Receipt>();
  useEffect(() => {
    let active = true;
    const initial = new URLSearchParams(window.location.search).get("study");
    if (initial) api<Board>("/picking/studies/" + encodeURIComponent(initial))
      .then(b => {if (active) setBoard(b);})
      .catch(e => {if (active) setLoadError(e.message);});
    api<Entry[]>("/picking/studies")
      .then((rows) => {
        if (active) setEntries(rows);
      })
      .catch((e) => {
        if (active) setLoadError(e.message);
      });
    return () => {
      active = false;
    };
  }, []);
  const [loadError, setLoadError] = useState("");
  function freeze(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void action.run(async () => {
      const conditions = Array.from({ length: count }, (_, i) => ({
        setup: form.get("setup" + i),
        incumbent_probability: Number(form.get("inc" + i)),
        candidate_probability: Number(form.get("cand" + i)),
        minutes_per_trial: Number(form.get("minutes" + i)),
      }));
      const result = await api<Board>("/picking/studies", {
        metric,
        study_key: form.get("key"),
        cell: form.get("cell"),
        ...(form.get("site") ? {site: form.get("site")} : {}),
        ...(form.get("task_family") ? {task_family: form.get("task_family")} : {}),
        gripper: form.get("gripper"),
        incumbent: form.get("incumbent"),
        candidate: form.get("candidate"),
        forecast_source: form.get("source"),
        conditions,
        ...(useRelease ? { release_rule: { allowed_failed_pairs: Number(form.get("allowance")),
          ...(form.get("lossLimit") !== "" ? {allowed_regressed_pairs: Number(form.get("lossLimit"))} : {}),
          miss_cost: Number(form.get("missCost")), unnecessary_hold_cost: Number(form.get("holdCost")) } } : {}),
      });
      setBoard(result);
      setEntries(await api<Entry[]>("/picking/studies"));
    });
  }
  function observe(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!board?.next_trial) return;
    const f = new FormData(event.currentTarget),
      path =
        "/picking/studies/" +
        board.study.study_id +
        "/trials/" +
        board.next_trial.trial_id +
        "/observation";
    void action.run(async () =>
      setBoard(
        await api<Board>(path, {
          physical_run_ref: f.get("ref"),
          ...(f.get("episode_manifest_id") ? {episode_manifest_id: f.get("episode_manifest_id")} : {}),
          operator: f.get("operator"),
          ...Object.fromEntries(["reset_seconds", "operator_seconds", "inference_usd"]
            .filter(key => f.has(key) && f.get(key) !== "").map(key => [key, Number(f.get(key))])),
          measured_at: new Date(String(f.get("when"))).toISOString(),
          items_lifted: Number(f.get("items")),
          cycle_seconds: Number(f.get("seconds")),
          pick_succeeded:
            board.study.metric === "pick_success"
              ? f.get("success") === "yes"
              : null,
          intervened: f.get("intervened") === "on",
        }),
      ),
    );
  }
  function dispose(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!board?.next_trial) return;
    const f = new FormData(event.currentTarget);
    const path = "/picking/studies/" + board.study.study_id + "/trials/" +
      board.next_trial.trial_id + "/disposition";
    void action.run(async () => setBoard(await api<Board>(path, {
      status: f.get("status"),
      reason: f.get("reason"),
      operator: f.get("operator"),
      recorded_at: new Date(String(f.get("recorded_at"))).toISOString(),
      ...(f.get("physical_run_ref") ? {physical_run_ref: f.get("physical_run_ref")} : {}),
      ...(f.get("episode_manifest_id") ? {episode_manifest_id: f.get("episode_manifest_id")} : {}),
    })));
  }
  return (
    <>
      <Heading section="Physical evaluation" title="Picking cell">
        Compare two policy revisions on the same reset conditions. Freeze
        forecasts before collecting measurements.
      </Heading>
      <p><a href="/promotion">Paired policy promotion replay</a> · <a href="/pilot">Physical pilot and field audit</a></p>
      {!board && <PickingReplay />}
      {!board && <ReleaseBenchmark />}
      {!board && (
        <PickingReference
          busy={action.busy}
          onReplicate={(key) =>
            void action.run(async () => {
              setBoard(
                await api<Board>("/picking/reference/replicate", {
                  study_key: key,
                }),
              );
              setEntries(await api<Entry[]>("/picking/studies"));
            })
          }
        />
      )}
      <ErrorText value={action.error || loadError} />
      <label>
        Study
        <select
          disabled={action.busy}
          value={board?.study.study_id ?? ""}
          onChange={(e) => {
            const id = e.target.value;
            if (!id) setBoard(undefined);
            else
              void action.run(async () =>
                setBoard(await api<Board>("/picking/studies/" + id)),
              );
          }}
        >
          <option value="">New study</option>
          {entries.map((s) => (
            <option key={s.artifact} value={s.artifact}>
              {s.study_key}
            </option>
          ))}
        </select>
      </label>
      {!board ? (
        <form onSubmit={freeze}>
          <section className="section">
            <h2>Freeze the comparison</h2>
            <div className="grid2">
              {field("Study key", "key")}
              {field("Cell identifier", "cell")}
              <label>Physical site ID (for manifest binding)<input name="site" maxLength={180}/></label>
              <label>Task family (for manifest binding)<input name="task_family" maxLength={180}/></label>
              {field("Gripper and configuration", "gripper")}
              {field("Forecast source and revision", "source")}
              {field("Incumbent revision", "incumbent")}
              {field("Candidate revision", "candidate")}
              <label>Forecast outcome<select value={metric} onChange={e => setMetric(e.target.value)}>
                <option value="double_pick">Lifted multiple items</option>
                <option value="pick_success">Operator-scored pick success</option>
              </select></label>
            </div>
          </section>
          {Array.from({ length: count }, (_, i) => (
            <fieldset className="panel" key={i}>
              <legend>Reset condition {i + 1}</legend>
              {field("Objects, pose and reset instructions", "setup" + i)}
              <div className="grid2" key={metric}>
                {field(
                  metric === "double_pick" ? "Incumbent double-pick probability" : "Incumbent pick success probability",
                  "inc" + i,
                  "number",
                  0,
                  1,
                  "any",
                )}
                {field(
                  metric === "double_pick" ? "Candidate double-pick probability" : "Candidate pick success probability",
                  "cand" + i,
                  "number",
                  0,
                  1,
                  "any",
                )}
              </div>
              {field(
                "Estimated trial minutes including reset",
                "minutes" + i,
                "number",
                0.001,
                1440,
                "any",
              )}
            </fieldset>
          ))}
          <div className="tools">
            <button
              type="button"
              disabled={count >= 24}
              onClick={() => setCount(count + 1)}
            >
              Add condition
            </button>
            <label><input type="checkbox" checked={useRelease} onChange={e => setUseRelease(e.target.checked)} /> Freeze a release rule</label>
            {useRelease && <><label>Allowed failed pairs
              <input type="number" name="allowance" defaultValue={0} min={0} max={count - 1} step={1} required />
            </label>
            <label>Allowed incumbent-only successes (optional)
              <input type="number" name="lossLimit" min={0} max={count} step={1}/>
            </label>
            <label>Missed failure cost (relative units)<input name="missCost" type="number" required min="0.001" step="any" defaultValue={10} /></label>
            <label>Unnecessary hold cost (relative units)<input name="holdCost" type="number" required min="0.001" step="any" defaultValue={1} /></label></>}
            <button disabled={action.busy}>Freeze predictions</button>
          </div>
        </form>
      ) : (
        <>
          <section className="section">
            <h2>{board.study.study_key}</h2>
            <p>
              {board.study.cell} · {board.study.gripper}
            </p>
            <p>
              Forecast source {board.study.forecast_source} · Frozen{" "}
              {board.frozen_at}
            </p>
            <code className="hash">{board.study.study_id}</code>
          </section>
          {board.release_decision && <section className="panel" aria-label="Release decision">
            <h2>Checklist decision · {board.release_decision.state}</h2>
            <p>The candidate must {board.study.metric === "pick_success" ? "complete the pick" : "lift exactly one item"} without intervention.
              Score each case after both policies run. The frozen checklist allows {board.release_decision.allowed} failed pairs.</p>
            <p>{board.release_decision.completed_pairs} of {board.release_decision.total_pairs} pairs completed.
              Failures across the whole checklist could range from {board.release_decision.failures} to {board.release_decision.upper}.</p>
            {board.study.pilot_arm && <p>Pilot arm {board.study.pilot_arm.strategy} · cap {board.study.pilot_arm.pair_cap} pairs and {board.study.pilot_arm.max_test_seconds} physical seconds · action {board.release_decision.pilot_action}.</p>}
            {board.release_decision.paired && <section aria-label="Paired promotion evidence">
              <h3>Paired promotion evidence</h3>
              <p>Candidate wins {board.release_decision.paired.counts.candidate_wins} · incumbent wins {board.release_decision.paired.counts.candidate_losses}
                {" "}· joint successes {board.release_decision.paired.counts.both_pass} · joint failures {board.release_decision.paired.counts.both_fail}.</p>
              <p>Candidate successes could range from {board.release_decision.paired.success_bounds.join(" to ")}.
                The job requires {board.release_decision.paired.required_successes}. Incumbent-only successes could range from{" "}
                {board.release_decision.paired.loss_bounds.join(" to ")}. The limit is {board.release_decision.paired.loss_limit}.</p>
              {board.release_decision.paired.loss_bounds[0] > board.release_decision.paired.loss_limit &&
                <p>The measured incumbent-only successes exceed the permitted losses.</p>}
              {board.release_decision.paired.success_bounds[1] < board.release_decision.paired.required_successes &&
                <p>Even if every remaining pair succeeds, the candidate misses the job floor.</p>}
              <ul>{Object.entries(board.release_decision.paired.outcomes).map(([setup, outcome]) =>
                <li key={setup}>{setup} · {outcome.replaceAll("_", " ")}</li>)}</ul>
              {board.release_decision.plan && <p>Shortest possible path to {board.release_decision.plan.target} ·{" "}
                {board.release_decision.plan.minutes} estimated minutes. {board.release_decision.plan.case_ids.join(" → ")}.
                {board.release_decision.plan.criterion === "paired_loss_limit" ? " This path requires incumbent successes paired with candidate failures." :
                  board.release_decision.plan.criterion === "candidate_floor" ? " This path requires enough candidate failures to miss the job floor." :
                  " This path requires enough favorable pairs to certify both limits."}</p>}
            </section>}
            {!board.release_decision.paired && board.release_decision.plan && board.next_trial && (!board.study.pilot_arm || board.study.pilot_arm.strategy === "WorldOS") && <p>If each listed candidate {board.release_decision.plan.target === "HOLD" ? "fails" : "passes"},
              the decision becomes {board.release_decision.plan.target} after {board.release_decision.plan.pairs} more matched pairs
              and an estimated {board.release_decision.plan.minutes} minutes. Run in order: {board.release_decision.plan.case_ids.join(" → ")}.</p>}
            <details><summary>Measured time and cost</summary>
              <p>Freeze to latest physical measurement: {board.release_decision.seconds_to_latest_measurement == null
                ? "awaiting a measurement" : board.release_decision.seconds_to_latest_measurement.toFixed(1) + " seconds"}.</p>
              <ul>{Object.entries(board.release_decision.measured_costs).map(([key, value]) =>
                <li key={key}>{key.replaceAll("_", " ")} · {value.total ?? "unknown"} ({value.reported} of {board.release_decision?.observed_trials} reported)</li>
              )}</ul></details>
            <button disabled={action.busy} onClick={() => void action.run(async () => {
              setReceipt(await api<Receipt>("/picking/studies/" + board.study.study_id + "/decision", {}));
            })}>Save decision receipt</button>
            {receipt?.study_id === board.study.study_id && <p>Saved {receipt.decision.state} at {receipt.decision.completed_pairs} completed pairs,
              {" "}{receipt.decision_delay_seconds.toFixed(1)} seconds after freeze.{" "}
              <a href={base + "/picking/decisions/" + receipt.decision_id}>Open immutable receipt</a>
              {" · "}<a href={"/truthbench?receipt=" + receipt.decision_id}>Inspect measured failures in TruthBench</a></p>}
            <p>This verdict applies to the named resets. Production failure rates require independent samples.</p>
          </section>}
          {board.next_trial ? (
            <section className="panel">
              <h2>Next physical trial</h2>
              <h3>{board.next_trial.revision}</h3>
              <p>{board.next_trial.setup}</p>
              <p>
                {board.next_trial.reason} · {board.next_trial.minutes} estimated
                minutes · probability gap per minute{" "}
                {board.next_trial.gap_per_minute.toFixed(3)}
              </p>
              <form key={board.next_trial.trial_id} onSubmit={observe}>
                <h3>Record measured outcome</h3>
                <div className="grid2">
                  {field("Physical run log or evidence reference", "ref")}
                  <label>Episode manifest ID (required for production observations)<input name="episode_manifest_id" maxLength={100}/></label>
                  {field("Operator", "operator")}
                  {field(
                    "Measurement time (local)",
                    "when",
                    "datetime-local",
                    undefined,
                    undefined,
                    "any",
                  )}
                  {field("Items lifted", "items", "number", 0, 100, "1")}
                  {field(
                    "Cycle seconds",
                    "seconds",
                    "number",
                    0.001,
                    86400,
                    "any",
                  )}
                </div>
                <label>
                  <input type="checkbox" name="intervened" /> Operator
                  intervened
                </label>
                {board.release_decision && <details open={board.study.pilot_arm ? true : undefined}><summary>Record time and inference spend</summary>
                  <label>Reset seconds <input type="number" required={!!board.study.pilot_arm} min="0" max="86400" step="any" name="reset_seconds" /></label>
                  <label>Operator seconds <input type="number" min="0" max="86400" step="any" name="operator_seconds" /></label>
                  <label>Inference spend (USD) <input type="number" min="0" step="any" name="inference_usd" /></label>
                </details>}
                {board.study.metric === "pick_success" && (
                  <label>
                    Physical pick succeeded
                    <select required name="success" defaultValue="">
                      <option value="">Select outcome</option>
                      <option value="yes">Yes</option>
                      <option value="no">No</option>
                    </select>
                  </label>
                )}
                <button disabled={action.busy}>Pair observation</button>
              </form>
              <details>
                <summary>Record a terminal disposition</summary>
                <p>Use this when the assigned trial will not receive a complete measurement. FAILED requires a physical run reference and matching episode manifest. A disposition is immutable.</p>
                <form onSubmit={dispose}>
                  <label>Status<select required name="status" defaultValue="">
                    <option value="">Choose status</option>
                    <option value="FAILED">Failed</option>
                    <option value="ABORTED">Aborted</option>
                    <option value="MISSING">Missing</option>
                    <option value="EXCLUDED">Excluded</option>
                  </select></label>
                  {field("Disposition reason", "reason")}
                  {field("Disposition operator", "operator")}
                  {field("Disposition time (local)", "recorded_at", "datetime-local", undefined, undefined, "any")}
                  <label>Physical run reference (required for FAILED)<input name="physical_run_ref" maxLength={180}/></label>
                  <label>Episode manifest ID (required for FAILED)<input name="episode_manifest_id" maxLength={100}/></label>
                  <button disabled={action.busy}>Save terminal disposition</button>
                </form>
              </details>
            </section>
          ) : (
            <p className="readout">
              {board.study.pilot_arm && board.release_decision?.state === "PENDING" ? "Test budget reached. The pilot records a hold." : board.release_decision?.state !== "PENDING" && board.release_decision ? "The frozen checklist has a conclusive decision." : board.trials.some(t => t.disposition) ? "No eligible trials remain. Recorded dispositions and unaccounted assignments stay visible; this is not a release decision." : "Matched trials complete. Review the evidence before planning independent repetitions."}
            </p>
          )}
          <section className="section">
            <h2>Predictions and physical observations</h2>
            <p>
              {board.study.metric === "pick_success"
                ? "Forecasts predict pick success."
                : "A double-pick means two or more items lifted."}{" "}
              Each row is one trial.
            </p>
            <div className="tablewrap">
              <table>
                <thead>
                  <tr>
                    <th>Reset</th>
                    <th>Policy</th>
                    <th>Forecast probability</th>
                    <th>Measured outcome</th>
                    <th>Evidence</th>
                  </tr>
                </thead>
                <tbody>
                  {board.trials.map((t) => (
                    <tr key={t.trial_id}>
                      <td>{t.setup}</td>
                      <td>
                        {t.role} · {t.revision}
                      </td>
                      <td>{(100 * t.probability).toFixed(1)}%</td>
                      <td>
                        {t.observation
                          ? `${board.study.metric === "pick_success" ? (t.observation.pick_succeeded ? "Success · " : "Failure · ") : ""}${t.observation.items_lifted} lifted · ${t.observation.cycle_seconds}s · ${t.observation.intervened ? "intervened" : "unassisted"}`
                          : t.disposition
                            ? `${t.disposition.status} · ${t.disposition.reason}`
                            : "Awaiting measurement"}
                      </td>
                      <td>
                        {t.observation && (
                          <>
                            {t.observation.physical_run_ref}
                            <br />
                            {t.observation.operator} ·{" "}
                            {t.observation.measured_at}
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </>
  );
}

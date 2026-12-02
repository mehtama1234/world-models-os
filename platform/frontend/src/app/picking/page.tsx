"use client";
import PickingReplay from "@/components/PickingReplay";
import PickingReference from "@/components/PickingReference";
import { FormEvent, useEffect, useState } from "react";
import { api, useAction } from "@/lib/api";
import { Heading, ErrorText } from "@/components/Shell";
type Trial = {
  trial_id: string;
  revision: string;
  role: string;
  setup: string;
  probability: number;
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
type Board = {
  study: {
    study_id: string;
    cell: string;
    gripper: string;
    forecast_source: string;
    metric: string;
    study_key: string;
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
  const [board, setBoard] = useState<Board>(),
    [entries, setEntries] = useState<Entry[]>([]),
    [count, setCount] = useState(1);
  const action = useAction();
  useEffect(() => {
    let active = true;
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
        study_key: form.get("key"),
        cell: form.get("cell"),
        gripper: form.get("gripper"),
        incumbent: form.get("incumbent"),
        candidate: form.get("candidate"),
        forecast_source: form.get("source"),
        conditions,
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
          operator: f.get("operator"),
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
  return (
    <>
      <Heading section="Physical evaluation" title="Picking cell">
        Compare two policy revisions on the same reset conditions. Freeze
        forecasts before collecting measurements.
      </Heading>
      {!board && <PickingReplay />}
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
              {field("Gripper and configuration", "gripper")}
              {field("Forecast source and revision", "source")}
              {field("Incumbent revision", "incumbent")}
              {field("Candidate revision", "candidate")}
            </div>
          </section>
          {Array.from({ length: count }, (_, i) => (
            <fieldset className="panel" key={i}>
              <legend>Reset condition {i + 1}</legend>
              {field("Objects, pose and reset instructions", "setup" + i)}
              <div className="grid2">
                {field(
                  "Incumbent double-pick probability",
                  "inc" + i,
                  "number",
                  0,
                  1,
                  "any",
                )}
                {field(
                  "Candidate double-pick probability",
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
            </section>
          ) : (
            <p className="readout">
              Matched trials complete. Review the evidence before planning
              independent repetitions.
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

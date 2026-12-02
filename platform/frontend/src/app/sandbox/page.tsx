"use client";
import { useEffect, useState } from "react";
import { S, api, useRead, useAction } from "@/lib/api";
import { Heading, ErrorText } from "@/components/Shell";
export default function Sandbox() {
  const templates = useRead<S["Template"][]>("/sandbox/templates"),
    act = useAction();
  const [name, setName] = useState(""),
    [code, setCode] = useState(""),
    [plan, setPlan] = useState(""),
    [run, setRun] = useState<S["SandboxRun"]>(),
    [obs, setObserved] = useState(""),
    [step, setStep] = useState(1),
    [saved, setSaved] = useState<S["Counterexample"]>();
  function select(t: S["Template"]) {
    setName(t.name);
    setCode(t.code);
    setPlan(JSON.stringify(t.plan, null, 2));
    setRun(undefined);
    setSaved(undefined);
  }
  useEffect(() => {
    if (templates.data?.[0]) select(templates.data[0]);
  }, [templates.data]);
  const tpl = templates.data?.find((t) => t.name === name);
  async function simulate() {
    if (!tpl) return;
    const m = await api<S["SavedModel"]>("/sandbox/compile", {
      name,
      code,
      invariants: tpl.invariants,
      initial_state: tpl.initial_state,
    });
    const r = await api<S["SandboxRun"]>("/sandbox/dry-run", {
      model_id: m.model_id,
      plan: JSON.parse(plan),
    });
    setRun(r);
    setStep(r.trace.length);
    setObserved(JSON.stringify(r.trace.at(-1)?.state, null, 2));
    setSaved(undefined);
  }
  async function observe() {
    if (run)
      setSaved(
        await api<S["Counterexample"]>("/sandbox/counterexample", {
          run_id: run.run_id,
          step,
          observed_state: JSON.parse(obs),
        }),
      );
  }
  return (
    <>
      <Heading section="Product C / Verification" title="Executable sandbox">
        Replay an enterprise plan against its transition rules and inspect each
        state change.
      </Heading>
      <ErrorText value={templates.error || act.error} />
      <div className="controls">
        <aside className="panel">
          <h2>Environment</h2>
          <label>
            Starter template
            <select
              value={name}
              onChange={(e) => {
                const t = templates.data?.find(
                  (t) => t.name === e.target.value,
                );
                if (t) select(t);
              }}
            >
              {templates.data?.map((t) => (
                <option key={t.name} value={t.name}>
                  {t.name.replaceAll("_", " ")}
                </option>
              ))}
            </select>
          </label>
          <p>{tpl?.description}</p>
          <small>Invariants</small>
          {tpl?.invariants.map((s) => (
            <pre key={s}>{s}</pre>
          ))}
        </aside>
        <section>
          <div className="grid2">
            <label>
              Transition function
              <textarea
                rows={15}
                spellCheck={false}
                value={code}
                onChange={(e) => {
                  setCode(e.target.value);
                  setRun(undefined);
                  setSaved(undefined);
                }}
              />
            </label>
            <label>
              Action plan
              <textarea
                rows={15}
                value={plan}
                onChange={(e) => {
                  setPlan(e.target.value);
                  setRun(undefined);
                  setSaved(undefined);
                }}
              />
            </label>
          </div>
          <div className="tools">
            <button
              disabled={!tpl || act.busy}
              onClick={() => act.run(simulate)}
            >
              Run dry-run
            </button>
          </div>
        </section>
      </div>
      {run && (
        <section className="section">
          <h2>Execution trace</h2>
          <p className={run.safe_to_execute ? "good" : "alert"}>
            {run.safe_to_execute
              ? "All invariants held"
              : "First invariant violation at step " + run.first_violation_step}
          </p>
          {run.trace.map((t) => (
            <details className="paper" key={t.step} open={!t.ok}>
              <summary>
                Step {t.step} · {t.ok ? "Pass" : "Violation"}
              </summary>
              <pre>{JSON.stringify(t.diff, null, 2)}</pre>
              {t.violations.map((v) => (
                <pre key={v} className="bad">
                  {v}
                </pre>
              ))}
            </details>
          ))}
          <h3>Observed state</h3>
          <label>
            Compare step
            <select
              value={step}
              onChange={(e) => {
                const i = Number(e.target.value);
                setStep(i);
                setObserved(JSON.stringify(run.trace[i - 1].state, null, 2));
                setSaved(undefined);
              }}
            >
              {run.trace.map((t) => (
                <option key={t.step}>{t.step}</option>
              ))}
            </select>
          </label>
          <label>
            Actual state from observation
            <textarea
              rows={4}
              value={obs}
              onChange={(e) => {
                setObserved(e.target.value);
                setSaved(undefined);
              }}
            />
          </label>
          <div className="tools">
            <button disabled={act.busy} onClick={() => act.run(observe)}>
              Submit counterexample
            </button>
          </div>
          {saved && (
            <>
              <h3>Regression saved</h3>
              <pre>{JSON.stringify(saved.diff, null, 2)}</pre>
              <code className="hash">{saved.case_id}</code>
            </>
          )}
        </section>
      )}
    </>
  );
}

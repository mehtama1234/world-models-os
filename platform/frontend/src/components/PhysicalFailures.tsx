"use client";
import { useState } from "react";
import { api, base, useAction, useRead } from "@/lib/api";
import { ErrorText } from "./Shell";

type PhysicalCase = {
  trial: string; setup: string; cell: string; incumbent: string; candidate: string;
  basis: string; verdict: string; source_url?: string; paired_outcome?: string;
  candidate_observation: {physical_run_ref?: string};
};
type Chain = {
  chain_id: string; hardware_repair_verified: boolean;
  motion: {proposed_safe: boolean; applied_safe: boolean; proposed_margin: number; applied_margin: number};
  job_regression: {invariant: string; failed_on_observation: boolean; passed_on_nominal_control: boolean};
};

export default function PhysicalFailures({ receipt }: { receipt: string | null }) {
  const query = receipt === null ? "" : "?receipt=" + encodeURIComponent(receipt);
  const {data, error} = useRead<PhysicalCase[]>("/truthbench/picking-cases" + query);
  const [trial, setTrial] = useState("");
  const [chain, setChain] = useState<Chain>();
  const action = useAction();
  const selected = data?.find(c => c.trial === trial) ?? data?.[0];
  return <section className="panel" aria-label="Physical failure replay">
    <h2>Replay a measured picking failure</h2>
    <p>{receipt ? "Sealed picking decision" : "RoboArena Berkeley decision replay"}</p>
    <ErrorText value={error || action.error} />
    {data && !data.length && <p>This receipt contains no completed pair with a failed candidate.</p>}
    {selected && <>
      <label>Failed physical trial
        <select disabled={action.busy} value={selected.trial} onChange={e => {
          setTrial(e.target.value); setChain(undefined);
        }}>{data?.map(c => <option key={c.trial} value={c.trial}>{c.setup} · {c.trial.slice(0, 8)}</option>)}</select>
      </label>
      <p>{selected.cell} · {selected.incumbent} / {selected.candidate} · recorded decision {selected.verdict}.</p>
      {selected.paired_outcome && <p>{selected.paired_outcome === "candidate_losses"
        ? "The incumbent completed this setup and the candidate failed it."
        : "Both revisions failed this setup."}</p>}
      {selected.source_url ? <p><a href={selected.source_url}>Original hardware session</a></p> :
        <p>Physical run {selected.candidate_observation.physical_run_ref}.</p>}
      <button disabled={action.busy} onClick={() => void action.run(async () => {
        setChain(await api<Chain>("/flywheel/picking/" + selected.trial + query, {}));
      })}>Replay physical case</button>
    </>}
    {chain && <>
      <h3>{chain.job_regression.failed_on_observation ? "Measured failure reproduced" : "Measured failure missed"}</h3>
      <p>Job rule <code>{chain.job_regression.invariant}</code>. The synthetic passing control
        {" "}{chain.job_regression.passed_on_nominal_control ? "passed" : "failed"}.</p>
      <p>In the simulated approach, the proposed motion {chain.motion.proposed_safe ? "satisfied" : "violated"} the stopping rule.
        The motion after the shield {chain.motion.applied_safe ? "satisfied" : "violated"} it.
        Stopping margin changed from {chain.motion.proposed_margin.toFixed(3)} to {chain.motion.applied_margin.toFixed(3)}.
        Verifying a repaired pick requires a new physical trial.</p>
      <a href={base + "/flywheel/picking/chains/" + chain.chain_id}>Open linked evidence</a>
    </>}
  </section>;
}

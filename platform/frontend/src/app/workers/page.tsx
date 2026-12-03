"use client";
import { useEffect, useState } from "react";
import { api, useAction } from "@/lib/api";
import { ErrorText, Heading, Metric } from "@/components/Shell";

type Worker = { worker_id: string; adapter: string; revision: string; hardware: string;
  operations: string[]; healthy: boolean; latency_ms?: number | null; cost_usd_per_call?: number | null;
  heartbeat_age_seconds?: number; breaker?: string; source?: string };
type Registry = { registered: Worker[]; local: Worker[] };
export default function WorkersPage() {
  const [data, setData] = useState<Registry>();
  const [error, setError] = useState("");
  const action = useAction();
  const [workerId, setWorkerId] = useState("edge-cosmo-a");
  const [endpoint, setEndpoint] = useState("http://127.0.0.1:8010");
  const [adapter, setAdapter] = useState("Cosmo_Small_WAM");
  const [revision, setRevision] = useState("cosmo-small-wam-52m-dino-ddim10");
  const [routeAdapter, setRouteAdapter] = useState("World_On_Rails_Sim");
  const [routeReceipt, setRouteReceipt] = useState<Record<string, unknown>>();
  const routeAction = useAction();
  async function refresh() { try { setData(await api<Registry>("/workers")); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); } }
  useEffect(() => { void refresh(); }, []);
  return <>
    <Heading section="WorldOS v5 · Compute" title="Federated worker mesh">Route compatible work by pinned revision, live heartbeat, queue, latency budget, and declared cost. Local kernels remain available for zero-GPU operation.</Heading>
    <ErrorText value={error || action.error || routeAction.error} />
    <div className="metrics">
      <Metric label="Registered workers" value={data?.registered.length ?? "—"} />
      <Metric label="Healthy remote" value={data?.registered.filter(w => w.healthy).length ?? "—"} />
      <Metric label="Local zero-GPU adapters" value={data?.local.length ?? "—"} />
    </div>
    <section className="panel"><h2>Worker registry</h2>
      <div className="tablewrap"><table><thead><tr><th>Worker</th><th>Adapter · revision</th><th>Hardware</th><th>Heartbeat</th><th>Operations</th><th>Cost / call</th></tr></thead>
      <tbody>{[...(data?.local ?? []), ...(data?.registered ?? [])].map(w => <tr key={w.worker_id}><td>{w.worker_id}<br/><strong>{w.healthy ? "HEALTHY" : "STALE / OPEN"}</strong></td><td>{w.adapter}<br/>{w.revision}</td><td>{w.hardware}</td><td>{w.source === "local_kernel" ? "local" : `${w.heartbeat_age_seconds ?? "—"} s`}</td><td>{w.operations.join(", ")}</td><td>{w.cost_usd_per_call == null ? "UNKNOWN" : `$${w.cost_usd_per_call}`}</td></tr>)}</tbody></table></div>
    </section>
    <section className="panel"><h2>Register HTTPAdapter v1 worker</h2><p>Registration pins its adapter and revision. The worker becomes routable after its first ready heartbeat.</p>
      <div className="controls"><label>Worker ID<input value={workerId} onChange={e=>setWorkerId(e.target.value)}/></label><label>Adapter<input value={adapter} onChange={e=>setAdapter(e.target.value)}/></label><label>Revision<input value={revision} onChange={e=>setRevision(e.target.value)}/></label><label>Worker base URL<input value={endpoint} onChange={e=>setEndpoint(e.target.value)}/></label></div>
      <button disabled={action.busy} onClick={()=>void action.run(async()=>{ await api("/workers/register", {worker_id:workerId,adapter,revision,endpoint,hardware:"edge_gpu",operations:["action","rollout","probe"]}); await api(`/workers/${encodeURIComponent(workerId)}/heartbeat`,{ready:true,queue_depth:0,latency_ms:100}); await refresh(); })}>Register and heartbeat</button>
    </section>
    <section className="panel"><h2>Route a deterministic probe</h2><div className="controls"><label>Adapter<select value={routeAdapter} onChange={e=>setRouteAdapter(e.target.value)}>{(data?.local ?? []).filter(w=>w.operations.includes("probe")).map(w=><option key={w.adapter} value={w.adapter}>{w.adapter.replaceAll("_"," ")}</option>)}</select></label></div>
      <button disabled={routeAction.busy} onClick={()=>void routeAction.run(async()=>setRouteReceipt(await api<Record<string,unknown>>("/workers/route",{operation:"probe",adapter:routeAdapter,payload:{axis:"control_purity",command:"MOVE_FWD"}})))}>Run probe through SLA router</button>
      {routeReceipt&&<div className="panel" style={{marginTop:"14px",overflowWrap:"anywhere"}}><strong>Route receipt</strong><pre>{JSON.stringify(routeReceipt,null,2)}</pre><p>Cost per 1,000 certified decisions: <strong>UNKNOWN</strong></p></div>}
    </section>
    <section className="panel"><h2>Decision cost</h2><p>Cost per 1,000 certified decisions is <strong>UNKNOWN</strong> until a certified-decision denominator and billing basis are recorded. Worker route receipts retain estimated per-call cost and observed latency separately.</p></section>
  </>;
}

"use client";
import { useEffect, useState } from "react";
import { api, useAction } from "@/lib/api";
import { ErrorText, Heading, Metric } from "@/components/Shell";

type Worker = { worker_id: string; protocol_version?: number | null; adapter: string; revision: string; hardware: string;
  operations: string[]; healthy: boolean; latency_ms?: number | null; cost_usd_per_call?: number | null;
  heartbeat_age_seconds?: number; breaker?: string; source?: string };
type Registry = { registered: Worker[]; local: Worker[] };
type RouteReceipt = { route_id: string; created_at: string; operation?: string; adapter?: string; attempted_worker?: string; attempted_workers?: string[]; worker_attempts?: { worker_id: string; observed_latency_ms: number; estimated_cost_usd?: number | null; error_type: string | null }[]; selected_worker?: string | null; revision?: string; observed_worker_latency_ms?: number | null; observed_route_latency_ms?: number | null; fallback_reason?: string | null; worker_error_type?: string | null; estimated_cost_usd?: number | null; estimated_route_cost_usd?: number | "UNKNOWN" | null };
type RouteMetrics = { window_size: number; route_count: number; latency_sample_count: number; route_latency_ms: { p50: number | null; p95: number | null; p99: number | null }; fallback_count: number; failed_route_count: number; cost_per_1000_certified_decisions: string; evidence_scope: string };
export default function WorkersPage() {
  const [data, setData] = useState<Registry>();
  const [routes, setRoutes] = useState<RouteReceipt[]>([]);
  const [routeMetrics, setRouteMetrics] = useState<RouteMetrics>();
  const [routeLimit, setRouteLimit] = useState(25);
  const [error, setError] = useState("");
  const action = useAction();
  const [workerId, setWorkerId] = useState("edge-cosmo-a");
  const [endpoint, setEndpoint] = useState("http://127.0.0.1:8010");
  const [adapter, setAdapter] = useState("Cosmo_Small_WAM");
  const [revision, setRevision] = useState("cosmo-small-wam-52m-dino-ddim10");
  const [routeAdapter, setRouteAdapter] = useState("World_On_Rails_Sim");
  const [routeReceipt, setRouteReceipt] = useState<Record<string, unknown>>();
  const routeAction = useAction();
  async function refresh(limit = routeLimit) { try { const [registry, recentRoutes, metrics] = await Promise.all([api<Registry>("/workers"), api<RouteReceipt[]>(`/workers/routes?limit=${limit}`), api<RouteMetrics>(`/workers/route-metrics?limit=${limit}`)]); setData(registry); setRoutes(recentRoutes); setRouteMetrics(metrics); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); } }
  function changeRouteLimit(limit: number) { setRouteLimit(limit); void refresh(limit); }
  useEffect(() => { void refresh(25); }, []);
  return <>
    <Heading section="WorldOS v5 · Compute" title="Federated worker mesh">Route by pinned revision, heartbeat, queue, worker-reported latency, and declared cost. On remote failure, try at most one additional compatible worker and record every attempt. Gateway-observed route latency is recorded separately; these filters are not an end-to-end SLA. Local kernels remain available for zero-GPU operation.</Heading>
    <ErrorText value={error || action.error || routeAction.error} />
    <div className="metrics">
      <Metric label="Registered workers" value={data?.registered.length ?? "—"} />
      <Metric label="Healthy remote" value={data?.registered.filter(w => w.healthy).length ?? "—"} />
      <Metric label="Local zero-GPU adapters" value={data?.local.length ?? "—"} />
    </div>
    <section className="panel"><h2>Worker registry</h2>
      <div className="tablewrap"><table><thead><tr><th>Worker</th><th>Protocol</th><th>Adapter · revision</th><th>Hardware</th><th>Heartbeat</th><th>Reported latency</th><th>Operations</th><th>Cost / call</th></tr></thead>
      <tbody>{[...(data?.local ?? []), ...(data?.registered ?? [])].map(w => <tr key={w.worker_id}><td>{w.worker_id}<br/><strong>{w.healthy ? "HEALTHY" : "STALE / OPEN"}</strong></td><td>{w.source === "local_kernel" ? "local" : w.protocol_version ? `HTTPAdapter v${w.protocol_version}` : "INCOMPATIBLE"}</td><td>{w.adapter}<br/>{w.revision}</td><td>{w.hardware}</td><td>{w.source === "local_kernel" ? "local" : `${w.heartbeat_age_seconds ?? "—"} s`}</td><td>{w.source === "local_kernel" || w.latency_ms == null ? "UNKNOWN" : `${w.latency_ms} ms (worker reported)`}</td><td>{w.operations.join(", ")}</td><td>{w.cost_usd_per_call == null ? "UNKNOWN" : `$${w.cost_usd_per_call}`}</td></tr>)}</tbody></table></div>
    </section>
    <section className="panel"><h2>Register HTTPAdapter v2 worker</h2><p>Registration pins protocol v2, adapter, and revision. Older registrations remain unhealthy until re-registered. HTTP workers accept remote probes and rollouts only; action inference remains local. The worker becomes routable after its first ready heartbeat.</p>
      <div className="controls"><label>Worker ID<input value={workerId} onChange={e=>setWorkerId(e.target.value)}/></label><label>Adapter<input value={adapter} onChange={e=>setAdapter(e.target.value)}/></label><label>Revision<input value={revision} onChange={e=>setRevision(e.target.value)}/></label><label>Worker base URL<input value={endpoint} onChange={e=>setEndpoint(e.target.value)}/></label></div>
      <button disabled={action.busy} onClick={()=>void action.run(async()=>{ await api("/workers/register", {worker_id:workerId,protocol_version:2,adapter,revision,endpoint,hardware:"edge_gpu",operations:["rollout","probe"]}); await api(`/workers/${encodeURIComponent(workerId)}/heartbeat`,{ready:true,queue_depth:0,latency_ms:100}); await refresh(); })}>Register and heartbeat</button>
    </section>
    <section className="panel"><h2>Route a deterministic probe</h2><div className="controls"><label>Adapter<select value={routeAdapter} onChange={e=>setRouteAdapter(e.target.value)}>{(data?.local ?? []).filter(w=>w.operations.includes("probe")).map(w=><option key={w.adapter} value={w.adapter}>{w.adapter.replaceAll("_"," ")}</option>)}</select></label></div>
      <button disabled={routeAction.busy} onClick={()=>void routeAction.run(async()=>{try { setRouteReceipt(await api<Record<string,unknown>>("/workers/route",{operation:"probe",adapter:routeAdapter,payload:{axis:"control_purity",command:"MOVE_FWD"}})); } finally { await refresh(); } })}>Run probe through worker router</button>
      {routeReceipt&&<div className="panel" style={{marginTop:"14px",overflowWrap:"anywhere"}}><strong>Route receipt</strong><pre>{JSON.stringify(routeReceipt,null,2)}</pre><p>Cost per 1,000 certified decisions: <strong>UNKNOWN</strong></p></div>}
    </section>
    <section className="panel"><h2>Recent route decisions</h2><p>Persisted attempts, including failures and fallbacks.</p><div className="controls"><label>History window<select value={routeLimit} onChange={e=>changeRouteLimit(Number(e.target.value))}><option value={25}>Last 25</option><option value={100}>Last 100</option><option value={200}>Last 200</option></select></label><button disabled={routeAction.busy} onClick={()=>void refresh()}>Refresh history</button></div><div className="tablewrap"><table><thead><tr><th>Worker attempts</th><th>Time (UTC)</th><th>Route</th><th>Selected worker</th><th>Adapter · revision</th><th>Observed latency</th><th>Fallback / error</th><th>Estimated route cost</th></tr></thead><tbody>{routes.map(r=><tr key={r.route_id}><td>{r.worker_attempts?.length ? r.worker_attempts.map(a=><div key={`${r.route_id}-${a.worker_id}`}>{a.worker_id}{a.error_type ? ` · ${a.error_type}` : " · OK"}<br/>declared estimate {a.estimated_cost_usd == null ? "UNKNOWN" : `$${a.estimated_cost_usd}`}</div>) : r.attempted_worker ?? "—"}</td><td><time dateTime={r.created_at}>{new Date(r.created_at).toLocaleString(undefined, { timeZone: "UTC" })}</time></td><td>{r.route_id.slice(0,12)}<br/>{r.operation ?? "—"}</td><td>{r.selected_worker ?? "NONE"}</td><td>{r.adapter ?? "—"}<br/>{r.revision ?? "—"}</td><td>worker {r.observed_worker_latency_ms == null ? "—" : `${r.observed_worker_latency_ms} ms`}<br/>route {r.observed_route_latency_ms == null ? "—" : `${r.observed_route_latency_ms} ms`}</td><td>{r.fallback_reason ?? "—"}{r.worker_error_type ? <><br/>{r.worker_error_type}</> : null}</td><td>{r.estimated_route_cost_usd == null || r.estimated_route_cost_usd === "UNKNOWN" ? "UNKNOWN" : `$${r.estimated_route_cost_usd}`}<br/>{r.selected_worker == null ? "first attempted rate" : "selected worker rate"} {r.estimated_cost_usd == null ? "UNKNOWN" : `$${r.estimated_cost_usd}`}</td></tr>)}</tbody></table></div></section>
    <section className="panel"><h2>Observed router window</h2><p>{routeMetrics?.evidence_scope ?? "No route evidence loaded."}</p><div className="metrics"><Metric label="History window" value={routeMetrics ? `Last ${routeMetrics.window_size}` : "—"}/><Metric label="Routes / latency samples" value={routeMetrics ? `${routeMetrics.route_count} / ${routeMetrics.latency_sample_count}` : "—"}/><Metric label="Route latency p50" value={routeMetrics?.route_latency_ms.p50 == null ? "UNKNOWN" : `${routeMetrics.route_latency_ms.p50} ms`}/><Metric label="p95 / p99" value={routeMetrics?.route_latency_ms.p95 == null ? "UNKNOWN" : `${routeMetrics.route_latency_ms.p95} / ${routeMetrics.route_latency_ms.p99} ms`}/><Metric label="Fallbacks / failed" value={routeMetrics ? `${routeMetrics.fallback_count} / ${routeMetrics.failed_route_count}` : "—"}/><Metric label="Cost / 1,000 certified decisions" value={routeMetrics?.cost_per_1000_certified_decisions ?? "UNKNOWN"}/></div></section>
    <section className="panel"><h2>Decision cost</h2><p>Cost per 1,000 certified decisions is <strong>UNKNOWN</strong> until a certified-decision denominator and billing basis are recorded. Route cost sums declared attempt estimates; it is not billed-cost accounting. Observed latency is recorded separately.</p></section>
  </>;
}

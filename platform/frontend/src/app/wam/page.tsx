"use client";
import { useEffect, useRef, useState } from "react";
import { api, base, S, useAction, useRead } from "@/lib/api";
import { Heading, Metric, ErrorText, Slider } from "@/components/Shell";

const DEFAULT_ACTION_ADAPTERS = [
  "Hybrid_3D_WAM",
  "Cosmo_Small_WAM",
  "Cosmo_Small_WAM_NoDINO",
] as const;

const ADAPTER_NOTES: Record<string, string> = {
  Cosmo_Small_WAM:
    "52M DiT + frozen DINOv2-small (~100 ms, 20-step layout trust / 50-step drift boundary).",
  Cosmo_Small_WAM_NoDINO:
    "52M DiT VAE-only ablation (exp040: degrades under visual setup shift).",
};

export default function Monitor() {
  const health = useRead<S["Health"]>("/health");
  const [adapter, setAdapter] = useState("Hybrid_3D_WAM");
  const [mode, setMode] = useState("fast_direct_wam"),
    [gain, setGain] = useState(0.45),
    [ticks, setTicks] = useState<S["Tick"][]>([]),
    [connected, setConnected] = useState(false);
  const id = useRef(""),
    action = useAction();
  const adapterOptions = Array.from(
    new Set([
      ...DEFAULT_ACTION_ADAPTERS,
      ...(health.data?.adapter_registry
        .filter((w) => w.operations.includes("action"))
        .map((w) => w.name) ?? []),
    ]),
  );
  function add(t: S["Tick"]) {
    setTicks((prev) =>
      prev.some((x) => x.tick_id === t.tick_id)
        ? prev
        : [...prev.slice(-39), t],
    );
  }
  useEffect(() => {
    id.current = crypto.randomUUID();
    let socket: WebSocket | undefined;
    const timer = setTimeout(() => {
      const root =
        process.env.NEXT_PUBLIC_WS_URL ||
        (base.startsWith("http") ? base : location.origin + base);
      const url = new URL(root + "/wam/telemetry");
      url.protocol =
        url.protocol === "https:" || url.protocol === "wss:" ? "wss:" : "ws:";
      url.searchParams.set("session_id", id.current);
      socket = new WebSocket(url);
      socket.onopen = () => setConnected(true);
      socket.onclose = () => setConnected(false);
      socket.onmessage = (e) => add(JSON.parse(e.data));
    }, 30);
    return () => {
      clearTimeout(timer);
      if (socket) {
        socket.onclose = null;
        socket.close();
      }
    };
  }, []);
  const last = ticks.at(-1);
  function tick(ood: boolean) {
    void action.run(async () =>
      add(
        await api<S["Tick"]>("/wam/step", {
          session_id: id.current,
          adapter,
          mode,
          true_gain: gain,
          state: last?.next_state,
          inject_ood_hallucination: ood,
        }),
      ),
    );
  }
  return (
    <>
      <Heading section="Product B / Control" title="Runtime monitor">
        Step the simulated plant and inspect the action the safety shield
        applies.
      </Heading>
      <div className="controls">
        <aside className="panel">
          <h2>Control loop</h2>
          <label>
            Model adapter
            <select
              value={adapter}
              onChange={(e) => setAdapter(e.target.value)}
            >
              {adapterOptions.map((name) => (
                <option key={name} value={name}>
                  {name.replaceAll("_", " ")}
                </option>
              ))}
            </select>
            {ADAPTER_NOTES[adapter] && <small>{ADAPTER_NOTES[adapter]}</small>}
            <ErrorText value={health.error} />
          </label>
          <label>
            Policy
            <select value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="fast_direct_wam">Fast direct WAM</option>
              <option value="slow_imagine_wam">Slow imagine WAM</option>
              <option value="nominal_vla">Nominal VLA</option>
            </select>
          </label>
          <Slider
            label="Actuator gain"
            value={gain}
            onChange={setGain}
            min={0.2}
            max={1.5}
            step={0.05}
          />
          <div className="tools">
            <button disabled={action.busy} onClick={() => tick(false)}>
              Step runtime
            </button>
            <button
              className="accent"
              disabled={action.busy}
              onClick={() => tick(true)}
            >
              Inject OOD
            </button>
          </div>
          <small>
            {connected ? "Telemetry connected" : "Connecting telemetry…"}
          </small>
        </aside>
        <section>
          <ErrorText value={action.error} />
          {last ? (
            <>
              <div className="metrics">
                <Metric
                  label="Modeled decode"
                  value={last.latency_ms.toFixed(1) + " ms"}
                />
                <Metric
                  label="Stopping margin"
                  value={last.applied_margin.toFixed(2)}
                />
                <Metric
                  label="Gain estimate"
                  value={last.estimated_gain.toFixed(2)}
                />
              </div>
              <p>
                Session p99 {last.p99_latency_ms.toFixed(1)} ms ·{" "}
                {last.nfe_steps} model evaluations · {last.kv_cache_mb} MB
                modeled KV cache
              </p>
              <h3>Control envelope</h3>
              <svg
                width="100%"
                height="83"
                viewBox="0 0 500 83"
                role="img"
                aria-label="Position bounds"
              >
                <rect x="10" y="28" width="480" height="12" fill="var(--line-strong)" />
                <path
                  d="M10 18v33 M490 18v33"
                  stroke="var(--rust)"
                  strokeWidth="3"
                />
                <circle
                  cy="34"
                  cx={
                    250 +
                    240 *
                      Math.max(
                        -1,
                        Math.min(1, last.next_state.position / last.p_max),
                      )
                  }
                  r="8"
                  fill="var(--espresso)"
                />
                <text x="10" y="68">
                  −{last.p_max}
                </text>
                <text x="470" y="68">
                  {last.p_max}
                </text>
              </svg>
              <p className={last.shield_intervened ? "alert" : "readout"}>
                {last.safety_state}
              </p>
            </>
          ) : (
            <p>Step the runtime to capture the first observation.</p>
          )}
        </section>
      </div>
      <section className="section">
        <h2>Tick history</h2>
        <div className="tablewrap">
          <table>
            <thead>
              <tr>
                <th>Tick</th>
                <th>Decode · ms</th>
                <th>SLA &lt;190 ms</th>
                <th>Proposed / applied</th>
                <th>Log likelihood</th>
                <th>Shield decision</th>
              </tr>
            </thead>
            <tbody>
              {ticks
                .slice()
                .reverse()
                .map((t) => (
                  <tr key={t.tick_id}>
                    <td>{t.sequence}</td>
                    <td>{t.latency_ms.toFixed(1)}</td>
                    <td>{t.sla_ok ? "Met" : "Missed"}</td>
                    <td>
                      {t.proposed_action.toFixed(2)} /{" "}
                      {t.applied_action.toFixed(2)}
                    </td>
                    <td>
                      {t.async_verifier.ood_log_likelihood?.toFixed(2) ??
                        "Pending"}
                    </td>
                    <td>{t.shield_reason.replaceAll("_", " ")}</td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}

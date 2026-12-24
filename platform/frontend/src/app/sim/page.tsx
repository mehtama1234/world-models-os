"use client";
import { useEffect, useRef, useState } from "react";
import {
  LineChart,
  ResponsiveContainer,
  Line,
  XAxis,
  YAxis,
  Tooltip,
} from "recharts";
import { api, S } from "@/lib/api";
import {
  Heading,
  Metric,
  Slider,
  ErrorText,
  AdapterSelect,
} from "@/components/Shell";

function Viewport({ points, title }: { points: number[][]; title: string }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const ctx = canvas.current?.getContext("2d");
    if (!ctx) return;
    ctx.clearRect(0, 0, 450, 260);
    ctx.strokeStyle = "#c8bfb0";
    ctx.beginPath();
    for (let x = 0; x < 450; x += 30) {
      ctx.moveTo(x, 0);
      ctx.lineTo(x, 260);
    }
    for (let y = 0; y < 260; y += 30) {
      ctx.moveTo(0, y);
      ctx.lineTo(450, y);
    }
    ctx.stroke();
    points.forEach(([x, y], i) => {
      ctx.fillStyle = i % 5 === 0 ? "#a64022" : "#413b33";
      ctx.beginPath();
      ctx.arc(225 + x, 130 - y, 3, 0, Math.PI * 2);
      ctx.fill();
    });
  }, [points]);
  return (
    <div>
      <h3>{title}</h3>
      <canvas
        ref={canvas}
        className="viewport"
        width={450}
        height={260}
        aria-label={title}
      />
    </div>
  );
}
export default function Studio() {
  const [adapter, setAdapter] = useState("Hybrid_3D_WAM");
  const [yaw, setYaw] = useState(360),
    [noise, setNoise] = useState(1.4),
    [mode, setMode] = useState("self_forcing"),
    [frame, setFrame] = useState(36);
  const [sim, setSim] = useState<S["Simulation"]>(),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(true);
  useEffect(() => {
    const c = new AbortController();
    setBusy(true);
    setError("");
    const timer = setTimeout(
      () =>
        api<S["Simulation"]>(
          "/sim/counterfactuals",
          { adapter, yaw_deg: yaw, noise_2d_px: noise, forcing_mode: mode },
          c.signal,
        )
          .then(setSim)
          .catch((e) => {
            if (!c.signal.aborted) setError(e.message);
          })
          .finally(() => {
            if (!c.signal.aborted) setBusy(false);
          }),
      180,
    );
    return () => {
      c.abort();
      clearTimeout(timer);
    };
  }, [yaw, noise, mode, adapter]);
  const f = sim?.frames[frame];
  return (
    <>
      <Heading section="Product A / Geometry" title="Counterfactual studio">
        Measure the drift between an image rollout and a persistent scene as the
        camera turns.
      </Heading>
      <div className="controls">
        <aside className="panel">
          <h2>Orbit controls</h2>
          <AdapterSelect
            operation="rollout"
            value={adapter}
            onChange={setAdapter}
          />
          <Slider
            label="Camera orbit · degrees"
            min={30}
            max={720}
            step={30}
            value={yaw}
            onChange={setYaw}
          />
          <Slider
            label="Image noise · px"
            min={0}
            max={5}
            step={0.1}
            value={noise}
            onChange={setNoise}
          />
          <label>
            Forcing mode
            <select value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="self_forcing">Self forcing</option>
              <option value="teacher_forcing">Teacher forcing</option>
            </select>
          </label>
          <p role="status">
            {busy ? "Computing orbit…" : sim ? "Rollout completed" : ""}
          </p>
        </aside>
        <section>
          <ErrorText value={error} />
          {sim && f && (
            <>
              <div className="metrics">
                <Metric
                  label="Image error"
                  value={sim.metrics["2d_rollout_loop_closure_px"] + " px"}
                />
                <Metric
                  label="Anchor error"
                  value={sim.metrics["3d_persistent_loop_closure_px"] + " px"}
                />
                <Metric
                  label="Reduction"
                  value={sim.metrics.error_reduction_factor + "×"}
                />
              </div>
              <div className="grid2">
                <Viewport
                  title="Unanchored image"
                  points={f.points_2d_unanchored}
                />
                <Viewport
                  title="Persistent points"
                  points={f.points_3d_projected}
                />
              </div>
              <Slider
                label="Replay frame"
                value={frame}
                min={0}
                max={sim.frames.length - 1}
                onChange={setFrame}
              />
              <p>Camera yaw {f.yaw_deg.toFixed(1)}°</p>
            </>
          )}
        </section>
      </div>
      {sim && (
        <section className="section">
          <h2>Rollout drift</h2>
          <div className="viz">
            <ResponsiveContainer width="100%" height="100%" minWidth={1}>
              <LineChart data={sim.drift_curve}>
                <XAxis dataKey="step" />
                <YAxis />
                <Tooltip />
                <Line
                  dataKey={sim.forcing_mode}
                  stroke="var(--rust)"
                  strokeWidth={2}
                  dot={false}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
          <code className="hash">{sim.sha256}</code>
        </section>
      )}
    </>
  );
}

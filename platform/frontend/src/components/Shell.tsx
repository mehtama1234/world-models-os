"use client";
import Link from "next/link";
import { S, useRead } from "@/lib/api";
import { usePathname } from "next/navigation";
const nav = [
  ["/app", "Overview"],
  ["/picking", "Picking cell"],
  ["/promotion", "Paired promotion"],
  ["/pilot", "Pilot & field audit"],
  ["/sim", "Counterfactual studio"],
  ["/wam", "Runtime monitor"],
  ["/sandbox", "Executable sandbox"],
  ["/truthbench", "TruthBench"],
  ["/passport", "Release passport"],
  ["/kernel", "World kernel"],
  ["/fleet", "Fleet rollout"],
  ["/workers", "Worker mesh"],
  ["/episodes", "Evidence intake"],
  ["/review", "Meaning review"],
  ["/dossier", "Decision dossier"],
  ["/arena", "Pareto arena"],
  ["/onboarding", "Prod preflight"],
  ["/retrain", "Retrain compiler"],
  ["/loop", "Closed loop"],
];
export function Shell({ children }: { children: React.ReactNode }) {
  const current = usePathname();
  if (current === "/") {
    return (
      <>
        <header className="bar landing-bar">
          <Link href="/" className="brand"><span className="brand-mark" aria-hidden="true">◉</span> WorldOS</Link>
          <span className="mast">WORLD MODEL OPERATING PLATFORM</span>
          <Link href="/app" className="landing-signin">Open the workspace <span aria-hidden="true">→</span></Link>
        </header>
        <main className="landing-main">{children}</main>
      </>
    );
  }
  return (
    <>
      <header className="bar">
        <Link href="/" className="brand">
          <span className="brand-mark" aria-hidden="true">
            ◉
          </span>{" "}
          WorldOS
        </Link>
        <span className="mast">WORLD MODEL OPERATING PLATFORM</span>
      </header>
      <div className="shell">
        <nav aria-label="Workspace">
          {nav.map(([url, title]) => (
            <Link
              key={url}
              href={url}
              aria-current={current === url ? "page" : undefined}
            >
              {title}
            </Link>
          ))}
        </nav>
        <main>{children}</main>
      </div>
    </>
  );
}
export function Heading({
  section,
  title,
  children,
}: {
  section: string;
  title: string;
  children?: React.ReactNode;
}) {
  return (
    <header className="heading">
      <span className="eyebrow">{section}</span>
      <h1>{title}</h1>
      {children && <p>{children}</p>}
    </header>
  );
}
export function ErrorText({ value }: { value?: string }) {
  return value ? (
    <p role="alert" className="alert">
      {value}
    </p>
  ) : null;
}
export function Metric({
  label,
  value,
}: {
  label: string;
  value: React.ReactNode;
}) {
  return (
    <div className="metric">
      <small>{label}</small>
      <strong>{value}</strong>
    </div>
  );
}
export function Slider({
  label,
  value,
  onChange,
  min,
  max,
  step = 1,
}: {
  label: string;
  value: number;
  onChange: (v: number) => void;
  min: number;
  max: number;
  step?: number;
}) {
  return (
    <label className="slider">
      <span>
        {label}
        <output>{value}</output>
      </span>
      <input
        aria-label={label}
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
      />
    </label>
  );
}

export function AdapterSelect({
  operation,
  value,
  onChange,
}: {
  operation: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const health = useRead<S["Health"]>("/health");
  return (
    <label>
      Model adapter
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {health.data?.adapter_registry
          .filter((w) => w.operations.includes(operation))
          .map((w) => (
            <option key={w.name} value={w.name}>
              {w.name.replaceAll("_", " ")}
            </option>
          ))}
      </select>
      <ErrorText value={health.error} />
    </label>
  );
}

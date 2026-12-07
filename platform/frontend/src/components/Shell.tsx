"use client";
import { useCallback, useState } from "react";
import Link from "next/link";
import { S, useRead } from "@/lib/api";
import { usePathname } from "next/navigation";
import { CommandPalette, WORKSPACE_NAV_GROUPS } from "./CommandPalette";

function StatusStrip({ onOpenPalette }: { onOpenPalette: () => void }) {
  const health = useRead<S["Health"]>("/health");
  const isReady = Boolean(health.data && !health.error);
  return (
    <div className="status-strip" aria-label="Workspace status">
      <span
        className={`status-pill ${isReady ? "ready" : "check"}`}
        data-testid="status-ready-pill"
      >
        <span className="status-dot" aria-hidden="true" />
        {isReady ? "API ready" : "API check"}
      </span>
      <span
        className="status-pill epistemic"
        data-testid="status-epistemic-pill"
        title="claims_allowed: false — draft awaiting independent human Meaning Review"
      >
        DRAFT_ONLY · unreviewed
      </span>
      <button
        type="button"
        className="status-pill cmdk-btn"
        data-testid="cmdk-trigger"
        onClick={onOpenPalette}
        aria-label="Open command palette"
      >
        ⌘K Jump
      </button>
    </div>
  );
}

export function Shell({ children }: { children: React.ReactNode }) {
  const current = usePathname();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [navOpen, setNavOpen] = useState(true);

  const closePalette = useCallback(() => setPaletteOpen(false), []);
  const togglePalette = useCallback(() => setPaletteOpen((v) => !v), []);

  if (current === "/") {
    return (
      <>
        <header className="bar landing-bar">
          <Link href="/" className="brand">
            <span className="brand-mark" aria-hidden="true">
              ◉
            </span>{" "}
            WorldOS
          </Link>
          <span className="mast">WORLD MODEL OPERATING PLATFORM</span>
          <Link href="/app" className="landing-signin">
            Open the workspace <span aria-hidden="true">→</span>
          </Link>
        </header>
        <main className="landing-main">{children}</main>
      </>
    );
  }
  return (
    <>
      <a className="skip-link" href="#main-content">
        Skip to workspace
      </a>
      <header className="bar workspace-bar">
        <div className="bar-brand">
          <Link href="/" className="brand">
            <span className="brand-mark" aria-hidden="true">
              ◉
            </span>{" "}
            WorldOS
          </Link>
          <span className="mast">WORLD MODEL OPERATING PLATFORM</span>
        </div>
        <StatusStrip onOpenPalette={() => setPaletteOpen(true)} />
      </header>
      <div className="shell">
        <nav aria-label="Workspace" data-open={navOpen ? "true" : "false"}>
          <button
            type="button"
            className="nav-toggle"
            aria-expanded={navOpen}
            onClick={() => setNavOpen((v) => !v)}
          >
            {navOpen ? "Hide menu" : "Show menu"}
          </button>
          <div className={`nav-groups${navOpen ? "" : " is-collapsed"}`}>
            {WORKSPACE_NAV_GROUPS.map((group) => (
              <div key={group.section} className="nav-group">
                <span className="nav-group-label">{group.section}</span>
                {group.items.map((item) => (
                  <Link
                    key={item.href}
                    href={item.href}
                    prefetch={false}
                    aria-current={current === item.href ? "page" : undefined}
                  >
                    {item.label}
                  </Link>
                ))}
              </div>
            ))}
          </div>
        </nav>
        <main id="main-content">{children}</main>
      </div>
      <CommandPalette
        open={paletteOpen}
        onClose={closePalette}
        onToggle={togglePalette}
        currentPath={current}
      />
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

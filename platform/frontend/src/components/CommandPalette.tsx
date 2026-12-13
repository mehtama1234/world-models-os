"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";

export interface NavItem {
  href: string;
  label: string;
}

export interface NavGroup {
  section: string;
  items: NavItem[];
}

export const WORKSPACE_NAV_GROUPS: NavGroup[] = [
  {
    section: "Mission Control",
    items: [
      { href: "/app", label: "Overview" },
      { href: "/frontier", label: "Frontier board" },
      { href: "/loop", label: "Closed loop" },
      { href: "/dossier", label: "Decision dossier" },
      { href: "/audit", label: "Audit ledger" },
    ],
  },
  {
    section: "Evaluation & Models",
    items: [
      { href: "/arena", label: "Pareto arena" },
      { href: "/retrain", label: "Retrain compiler" },
      { href: "/truthbench", label: "TruthBench" },
      { href: "/sim", label: "Counterfactual studio" },
      { href: "/sandbox", label: "Executable sandbox" },
    ],
  },
  {
    section: "Physical & Fleet",
    items: [
      { href: "/picking", label: "Picking cell" },
      { href: "/episodes", label: "Evidence intake" },
      { href: "/wam", label: "Runtime monitor" },
      { href: "/wam-verify", label: "WAM Verify" },
      { href: "/fleet", label: "Fleet rollout" },
      { href: "/workers", label: "Worker mesh" },
      { href: "/pilot", label: "Pilot & field audit" },
    ],
  },
  {
    section: "Governance & Ops",
    items: [
      { href: "/promotion", label: "Paired promotion" },
      { href: "/passport", label: "Release passport" },
      { href: "/kernel", label: "World kernel" },
      { href: "/review", label: "Meaning review" },
      { href: "/onboarding", label: "Prod preflight" },
    ],
  },
];

export interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  onToggle: () => void;
  currentPath?: string;
  groups?: NavGroup[];
}

export function CommandPalette({
  open,
  onClose,
  onToggle,
  currentPath,
  groups = WORKSPACE_NAV_GROUPS,
}: CommandPaletteProps) {
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        onToggle();
      } else if (e.key === "Escape" && open) {
        e.preventDefault();
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose, onToggle]);

  useEffect(() => {
    if (open) {
      setQuery("");
      setActiveIndex(0);
      requestAnimationFrame(() => inputRef.current?.focus());
    }
  }, [open]);

  const filteredGroups = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return groups;
    return groups
      .map((group) => ({
        section: group.section,
        items: group.items.filter(
          (item) =>
            item.label.toLowerCase().includes(q) ||
            item.href.toLowerCase().includes(q) ||
            group.section.toLowerCase().includes(q),
        ),
      }))
      .filter((group) => group.items.length > 0);
  }, [groups, query]);

  const flatItems = useMemo(
    () =>
      filteredGroups.flatMap((group) =>
        group.items.map((item) => ({ ...item, section: group.section })),
      ),
    [filteredGroups],
  );

  useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  function navigate(href: string) {
    onClose();
    router.push(href);
  }

  function handleInputKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (flatItems.length > 0) {
        setActiveIndex((prev) => (prev + 1) % flatItems.length);
      }
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (flatItems.length > 0) {
        setActiveIndex(
          (prev) => (prev - 1 + flatItems.length) % flatItems.length,
        );
      }
    } else if (e.key === "Enter") {
      e.preventDefault();
      const selected = flatItems[activeIndex] ?? flatItems[0];
      if (selected) navigate(selected.href);
    } else if (e.key === "Escape") {
      e.preventDefault();
      onClose();
    }
  }

  if (!open) return null;

  let runningIndex = 0;

  return (
    <div
      className="cmdk-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="cmdk-dialog"
        role="dialog"
        aria-modal="true"
        aria-label="Jump to workspace view"
        data-testid="cmdk-dialog"
      >
        <div className="cmdk-header">
          <input
            ref={inputRef}
            type="search"
            className="cmdk-input"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={handleInputKeyDown}
            placeholder="Jump to view, route, or section…"
            aria-label="Filter workspace routes"
            data-testid="cmdk-input"
          />
          <button
            type="button"
            className="cmdk-close"
            onClick={onClose}
            aria-label="Close command palette"
          >
            Esc
          </button>
        </div>

        <div className="cmdk-list" role="listbox" aria-label="Workspace routes">
          {filteredGroups.length === 0 ? (
            <p className="cmdk-empty">No workspace views match &ldquo;{query}&rdquo;.</p>
          ) : (
            filteredGroups.map((group) => (
              <div key={group.section} className="cmdk-group">
                <div className="cmdk-group-label">{group.section}</div>
                {group.items.map((item) => {
                  const idx = runningIndex++;
                  const isActive = idx === activeIndex;
                  const isCurrent = currentPath === item.href;
                  return (
                    <button
                      key={item.href}
                      type="button"
                      role="option"
                      aria-selected={isActive}
                      className={`cmdk-item${isActive ? " active" : ""}${isCurrent ? " current" : ""}`}
                      onMouseEnter={() => setActiveIndex(idx)}
                      onClick={() => navigate(item.href)}
                    >
                      <span className="cmdk-item-label">{item.label}</span>
                      <span className="cmdk-item-href mono">{item.href}</span>
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>

        <div className="cmdk-footer">
          <span>↑↓ Navigate</span>
          <span>↵ Open</span>
          <span>Esc Close</span>
        </div>
      </div>
    </div>
  );
}

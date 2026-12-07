"use client";
/**
 * Ported from @mehtama1234/signal-desk-ui (src/charts/EvidenceKindMatrix.tsx).
 * Self-contained client component with zero external npm dependencies.
 */
import { createElement, useId } from "react";
import type { ReactNode } from "react";
import "./charts.css";

function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

export type StatusKind =
  | "public"
  | "company"
  | "reading"
  | "proposal"
  | "illustrative";

const STATUS_LABELS: Record<StatusKind, string> = {
  public: "Public evidence",
  company: "Company report",
  reading: "Our reading",
  proposal: "Our proposal",
  illustrative: "Illustrative",
};

const FIGURES = {
  area: "Area",
  none: "none",
  notRanked:
    "Columns sit side by side and are not ranked. An empty cell reads \"none\".",
  findings: (n: number) => `${n} ${n === 1 ? "item" : "items"}`,
} as const;

export interface MatrixFinding {
  /** Optional finding number, written before its title. */
  n?: number;
  title: ReactNode;
  /** Optional link target; when omitted, title renders as plain strong text. */
  href?: string;
  /** The row it sits in: one of the areas' ids. */
  area: string;
  /** The kind of evidence behind its lead figure: the column. */
  kind: StatusKind;
  /** The lead figure, as text ("0 / 6", "ISSUED", "false"). */
  figure?: ReactNode;
  /** A short line under the figure explaining scope or boundary. */
  note?: ReactNode;
}

export interface EvidenceKindMatrixProps {
  /** The rows, in reading order. */
  areas: Array<{ id: string; name: ReactNode }>;
  findings: MatrixFinding[];
  /** The columns, side by side and never ranked. */
  kinds?: StatusKind[];
  /** Optional display-label overrides per evidence kind column. */
  kindLabels?: Partial<Record<StatusKind, string>>;
  /** Optional custom note explaining the non-ranked epistemic boundary. */
  note?: ReactNode;
  /** The matrix's name, read aloud. */
  label: string;
  /** Heading level of each area's name (default 3). */
  headingLevel?: 2 | 3 | 4;
  className?: string;
}

const DEFAULT_KINDS: StatusKind[] = ["public", "company", "reading", "illustrative"];

function StatusTag({
  kind,
  children,
}: {
  kind: StatusKind;
  children?: ReactNode;
}) {
  return (
    <span className={cx("sd-tag", `sd-tag--${kind}`)}>
      {children ?? STATUS_LABELS[kind]}
    </span>
  );
}

/**
 * EvidenceKindMatrix: areas down, kinds of evidence across, titles and figures only.
 * Kinds sit side by side and are never ranked. An empty cell reads "none", never a flag.
 * On narrow screens each area lists only the kinds it has, each under its tag.
 */
export function EvidenceKindMatrix({
  areas,
  findings,
  kinds = DEFAULT_KINDS,
  kindLabels,
  note,
  label,
  headingLevel = 3,
  className,
}: EvidenceKindMatrixProps) {
  const reactId = useId();
  const id = `evm-${reactId.replace(/[^a-zA-Z0-9_-]/g, "")}`;

  return (
    <div className={cx("sd-evm", className)} role="group" aria-labelledby={`${id}-l`}>
      <p className="sd-evm__note" id={`${id}-l`}>
        <span className="sd-vh">{label}. </span>
        {note ?? FIGURES.notRanked}
      </p>
      <div className="sd-evm__grid">
        <div className="sd-evm__line sd-evm__line--head" aria-hidden="true">
          <span className="sd-evm__hd">{FIGURES.area}</span>
          {kinds.map((k) => (
            <span className="sd-evm__hd" key={k}>
              <StatusTag kind={k}>{kindLabels?.[k] ?? STATUS_LABELS[k]}</StatusTag>
              <span className="sd-evm__count">
                {FIGURES.findings(findings.filter((f) => f.kind === k).length)}
              </span>
            </span>
          ))}
        </div>
        {areas.map((a) => {
          const mine = findings.filter((f) => f.area === a.id);
          const hid = `${id}-${a.id}`;
          return (
            <section className="sd-evm__line" key={a.id} aria-labelledby={hid}>
              <div className="sd-evm__area">
                {createElement(
                  `h${headingLevel}`,
                  { className: "sd-evm__name", id: hid },
                  a.name,
                )}
                <span className="sd-evm__count">{FIGURES.findings(mine.length)}</span>
              </div>
              {kinds.map((k) => {
                const items = mine.filter((f) => f.kind === k);
                return (
                  <div
                    className={cx("sd-evm__cell", !items.length && "is-empty")}
                    key={k}
                  >
                    <span className="sd-evm__kind">
                      <StatusTag kind={k}>
                        {kindLabels?.[k] ?? STATUS_LABELS[k]}
                      </StatusTag>
                    </span>
                    {items.length ? (
                      <ul className="sd-evm__items">
                        {items.map((f, i) => (
                          <li key={i} className="sd-evm__item">
                            {f.href ? (
                              <a className="sd-evm__link" href={f.href}>
                                {f.n !== undefined && <>{f.n} · </>}
                                {f.title}
                              </a>
                            ) : (
                              <span className="sd-evm__title">
                                {f.n !== undefined && <>{f.n} · </>}
                                {f.title}
                              </span>
                            )}
                            {f.figure !== undefined && (
                              <span className="sd-evm__fig">{f.figure}</span>
                            )}
                            {f.note && <span className="sd-evm__small">{f.note}</span>}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <span className="sd-evm__small">{FIGURES.none}</span>
                    )}
                  </div>
                );
              })}
            </section>
          );
        })}
      </div>
    </div>
  );
}

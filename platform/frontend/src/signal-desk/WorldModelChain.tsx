"use client";

/*
 * Standalone port of WorldModelChain & FrWorldModelsBoard from
 * @mehtama1234/signal-desk-ui (src/research/WorldModelChain.tsx & src/boards/FrWorldModels.tsx).
 * Zero external dependencies; styled via scoped ./world-model-chain.css (.sd-wmc).
 */

import { Fragment, useId, useState, type ReactNode } from "react";
import {
  FR_WORLD_MODELS_GROUPS,
  FR_WORLD_MODELS_L,
  FR_WORLD_MODELS_TEXT,
  FR_WORLD_MODELS_TRENDS,
  STATUS_LABELS,
  WORLD_MODELS_BOARD as W,
  type ChainGroup,
  type ChainText,
  type ChainTrend,
  type StatusKind,
} from "./FrWorldModels.data";
import "./world-model-chain.css";

function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

function StatusTag({
  kind,
  children,
  onDark,
  className,
}: {
  kind: StatusKind;
  children?: ReactNode;
  onDark?: boolean;
  className?: string;
}) {
  return (
    <span
      className={cx(
        "sd-wmc__tag",
        `sd-wmc__tag--${kind}`,
        onDark && "sd-wmc__tag--dark",
        className,
      )}
    >
      {children ?? STATUS_LABELS[kind]}
    </span>
  );
}

export interface WorldModelChainProps {
  trends: ChainTrend[];
  groups: ChainGroup[];
  /** The basic limits in the order the table reads them. */
  limits: string[];
  text: ChainText;
  /** The trend open at first (0-based). */
  initial?: number;
  className?: string;
}

const LENS_TAG: StatusKind[] = ["public", "company", "reading"];

/**
 * World model chain (FrWorldModels): one field from start to finish as a chain of trends
 * in three groups (mechanisms, systems in production, evaluation and cost).
 */
export function WorldModelChain({
  trends,
  groups,
  limits,
  text: X,
  initial = 0,
  className,
}: WorldModelChainProps) {
  const [selectedIndex, setSelectedIndex] = useState(initial);
  const uid = useId();
  const safeIndex = Math.max(0, Math.min(selectedIndex, trends.length - 1));
  const cur = trends[safeIndex]!;

  const groupName = (g: string) =>
    groups.find((item) => item.key === g)?.name ?? g;
  const formatNo = (k: number) => String(k + 1).padStart(2, "0");

  const renderTile = (item: ChainTrend, k: number) => (
    <button
      key={item.title}
      type="button"
      className="sd-wmc__tile"
      data-testid="wmc-trend-tile"
      data-trend-index={k}
      aria-pressed={k === safeIndex}
      aria-label={W.tileAria(k + 1, groupName(item.g), item.short, item.limit)}
      onClick={() => setSelectedIndex(k)}
    >
      <span className="sd-wmc__no">{formatNo(k)}</span>
      <span className="sd-wmc__nm">{item.short}</span>
      <span className="sd-wmc__pw">{item.limit}</span>
    </button>
  );

  const lensText = [cur.aca, cur.lab, cur.ind];
  const lenses = W.lenses.map((label, k) => (
    <div key={label} className="sd-wmc__lens">
      <b className="sd-wmc__lk">{label}</b>
      <StatusTag kind={LENS_TAG[k]!} />
      <p className="sd-wmc__lp">{lensText[k]}</p>
    </div>
  ));

  return (
    <div
      data-sd-part="WorldModelChain"
      className={cx("sd-wmc", className)}
    >
      <div className="sd-wmc__page">
        <header className="sd-wmc__band">
          <span className="sd-wmc__kick">{X.kicker}</span>
          <h2 className="sd-wmc__h1">
            {X.title} <em>{X.titleEm}</em>
          </h2>
          <p className="sd-wmc__dek">{X.dek}</p>
          <div className="sd-wmc__tags">
            {X.tags.map((tag) => (
              <StatusTag key={tag.text} kind={tag.kind} onDark>
                {tag.text}
              </StatusTag>
            ))}
          </div>
        </header>

        <div className="sd-wmc__main">
          <section className="sd-wmc__stack" aria-labelledby={`${uid}-a`}>
            <h3 id={`${uid}-a`} className="sd-wmc__lab">
              {W.answer}
            </h3>
            <p className="sd-wmc__lead">{X.lead}</p>
            <p className="sd-wmc__para">{X.para}</p>
          </section>

          <section className="sd-wmc__mv" aria-label={W.statsAria}>
            {X.figures.map((fig) => (
              <div
                key={fig.v}
                className={cx("sd-wmc__stat", fig.up && "is-up")}
              >
                <b className="sd-wmc__statn">{fig.v}</b>
                <span className="sd-wmc__statt">{fig.t}</span>
              </div>
            ))}
          </section>

          <section className="sd-wmc__card is-key" aria-labelledby={`${uid}-c`}>
            <div className="sd-wmc__head">
              <div>
                <span className="sd-wmc__lab">{W.chain}</span>
                <h3 id={`${uid}-c`} className="sd-wmc__h2">
                  {X.chainHead}
                </h3>
              </div>
              <StatusTag kind="reading">{W.chainTag}</StatusTag>
            </div>
            <div
              className="sd-wmc__chain"
              role="group"
              aria-label={X.chainAria}
            >
              {groups.map((gr, gk) => (
                <Fragment key={gr.key}>
                  {gk > 0 && (
                    <div className="sd-wmc__arr" aria-hidden="true">
                      →
                    </div>
                  )}
                  <div className="sd-wmc__grp">
                    <div className="sd-wmc__gh">
                      <span className="sd-wmc__gn">{gr.name}</span>
                      <span className="sd-wmc__gq">{gr.line}</span>
                    </div>
                    <div
                      className={cx(
                        "sd-wmc__cells",
                        gr.cols === 2 && "is-two",
                      )}
                    >
                      {trends.map((item, k) =>
                        item.g === gr.key ? renderTile(item, k) : null,
                      )}
                    </div>
                  </div>
                </Fragment>
              ))}
            </div>
            <p className="sd-wmc__back">
              {X.back} <StatusTag kind="reading" />
            </p>
            <p className="sd-wmc__meta">{X.scaleNote}</p>
          </section>

          <section
            className="sd-wmc__card is-key"
            data-testid="wmc-trend-detail"
            aria-labelledby={`${uid}-i`}
          >
            <div className="sd-wmc__head">
              <div>
                <span className="sd-wmc__lab">
                  {W.inside(groupName(cur.g))}
                </span>
                <h3
                  id={`${uid}-i`}
                  className="sd-wmc__h2"
                  data-testid="wmc-trend-title"
                >
                  {cur.title}
                </h3>
              </div>
              <div className="sd-wmc__tags">
                <span className="sd-wmc__lim">{W.limitChip(cur.limit)}</span>
                <StatusTag kind="public">{W.namedTag}</StatusTag>
              </div>
            </div>
            <p className="sd-wmc__q">{cur.q}</p>
            <div className="sd-wmc__det">
              <div className="sd-wmc__left">
                <div className="sd-wmc__box">
                  <span className="sd-wmc__k">{W.plain}</span>
                  <p className="sd-wmc__p">{cur.plain}</p>
                </div>
                <span className="sd-wmc__lab">{W.lensHead}</span>
                {lenses}
              </div>
              <div className="sd-wmc__right">
                <div className="sd-wmc__box is-hold">
                  <span className="sd-wmc__k">{W.shortcut}</span>
                  <p className="sd-wmc__p">{cur.shortcut}</p>
                </div>
                <div className="sd-wmc__box is-lim">
                  <span className="sd-wmc__k">{W.limitBox(cur.limit)}</span>
                  <p className="sd-wmc__p">{cur.gap}</p>
                </div>
                <div className="sd-wmc__box is-dis">
                  <div className="sd-wmc__kt">
                    <span className="sd-wmc__k">{W.wrong}</span>
                    <StatusTag kind="reading">{W.wrongTag}</StatusTag>
                  </div>
                  <p className="sd-wmc__p">{cur.dis}</p>
                </div>
                <div className="sd-wmc__box is-num">
                  <div className="sd-wmc__kt">
                    <span className="sd-wmc__k">{W.number}</span>
                    <StatusTag kind={cur.nt} />
                  </div>
                  <b className="sd-wmc__big">{cur.num}</b>
                  <p className="sd-wmc__p">{cur.says}</p>
                  <small className="sd-wmc__small">{W.source(cur.src)}</small>
                </div>
              </div>
            </div>
          </section>

          <section className="sd-wmc__card" aria-labelledby={`${uid}-x`}>
            <div className="sd-wmc__head">
              <div>
                <span className="sd-wmc__lab">{W.connect}</span>
                <h3 id={`${uid}-x`} className="sd-wmc__h2">
                  {X.connectHead}
                </h3>
              </div>
              <StatusTag kind="reading" />
            </div>
            <p className="sd-wmc__para">{X.connectText}</p>
            <div className="sd-wmc__mxw">
              <table className="sd-wmc__mx" aria-label={X.tableAria}>
                <thead>
                  <tr>
                    <th scope="col">{W.limitCol}</th>
                    {X.colHeads.map((heading) => (
                      <th key={heading} scope="col">
                        {heading}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {limits.map((limit) => (
                    <tr
                      key={limit}
                      className={cx(limit === cur.limit && "is-on")}
                    >
                      <th scope="row">{limit}</th>
                      {groups.map((gr) => (
                        <td key={gr.key}>
                          {trends.map((item, k) =>
                            item.limit === limit && item.g === gr.key ? (
                              <button
                                key={item.title}
                                type="button"
                                className={cx(
                                  "sd-wmc__pill",
                                  k === safeIndex && "is-on",
                                )}
                                onClick={() => setSelectedIndex(k)}
                              >
                                {item.short}
                              </button>
                            ) : null,
                          )}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="sd-wmc__meta">{X.connectNote}</p>
          </section>

          <section className="sd-wmc__care" aria-labelledby={`${uid}-r`}>
            <h3 id={`${uid}-r`} className="sd-wmc__lab">
              {W.care}
            </h3>
            <ul className="sd-wmc__ul">
              {X.care.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </section>

          <footer className="sd-wmc__prov">{X.source}</footer>
        </div>
      </div>
    </div>
  );
}

export type FrWorldModelsBoardProps = Partial<WorldModelChainProps>;

/**
 * Full 12-trend FrWorldModels board ported from @mehtama1234/signal-desk-ui.
 */
export function FrWorldModelsBoard(props: FrWorldModelsBoardProps) {
  return (
    <WorldModelChain
      trends={FR_WORLD_MODELS_TRENDS}
      groups={FR_WORLD_MODELS_GROUPS}
      limits={FR_WORLD_MODELS_L}
      text={FR_WORLD_MODELS_TEXT}
      {...props}
    />
  );
}

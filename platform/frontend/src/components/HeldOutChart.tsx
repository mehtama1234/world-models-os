/** Held-out success rate per destination, both policies, drawn in the house ink.
 *  Shape tells the policies apart (filled disc, open ring); the one rust mark is the gap WorldOS was judged on. */
type Row = { condition: string; held_out_wins: number[]; held_out_pairs: number };

export default function HeldOutChart({ rows, policies, best }: { rows: Row[]; policies: string[]; best: string[] }) {
  const focus = best.length === 1 ? best[0] : null;
  const pct = (w: number, n: number) => (n ? (100 * w) / n : 0);
  return (
    <figure className="hk-figure held-out" aria-labelledby="held-out-cap">
      <p className="held-out__key">
        {policies.map((p, i) => (
          <span key={p}><span className={"held-out__dot" + (i ? " is-ring" : "")} aria-hidden="true" />{p}</span>
        ))}
      </p>
      <div className="held-out__rows">
        {rows.map((r) => {
          const xs = r.held_out_wins.map((w) => pct(w, r.held_out_pairs));
          const lo = Math.min(...xs), hi = Math.max(...xs);
          return (
            <div className="held-out__row" key={r.condition}>
              <span className="held-out__name">{r.condition}</span>
              <div className="held-out__track" role="img"
                aria-label={r.condition + ": " + policies.map((p, i) => p + " " + r.held_out_wins[i] + " of " + r.held_out_pairs).join(", ")}>
                <span className={"held-out__gap" + (r.condition === focus ? " is-focus" : "")} style={{ left: lo + "%", width: hi - lo + "%" }} />
                {xs.map((x, i) => <span key={i} className={"held-out__dot" + (i ? " is-ring" : "")} style={{ left: x + "%" }} />)}
              </div>
              <span className="held-out__val">{r.held_out_wins.map((w) => w + " of " + r.held_out_pairs).join(" / ")}</span>
            </div>
          );
        })}
        <div className="held-out__row held-out__axis" aria-hidden="true">
          <span />
          <div className="held-out__ticks"><span>0%</span><span>50%</span><span>100%</span></div>
          <span />
        </div>
      </div>
      <figcaption className="hk-figplate" id="held-out-cap">
        <b className="hk-figplate__n">FIG. 1</b>
        <span className="hk-figplate__t">Held-out successes over attempts, by destination. The line is the gap between the two policies.</span>
        <span className="hk-pill hk-label" data-hk-label>Measured</span>
      </figcaption>
    </figure>
  );
}

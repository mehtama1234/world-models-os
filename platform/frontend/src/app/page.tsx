import Link from "next/link";

const capabilities = [
  { number: "01", title: "Run bounded worlds", copy: "Compare counterfactual rollouts in simulation, inspect runtime traces, and keep each action inside declared limits.", href: "/sim", label: "Explore simulation" },
  { number: "02", title: "Route across workers", copy: "Register version-pinned workers, probe their declared operations, and inspect routing receipts and failure history.", href: "/workers", label: "Explore worker mesh" },
  { number: "03", title: "Keep evidence attached", copy: "Review source-bound findings, certification runs, promotion decisions, and field audit records with their limits visible.", href: "/truthbench", label: "Explore evidence" },
];

export default function Landing() {
  return (
    <>
      <section className="landing-hero">
        <div className="landing-copy">
          <span className="eyebrow">A workspace for world models</span>
          <h1>Give every decision a world it can answer to.</h1>
          <p className="landing-lede">WorldOS brings simulation, runtime controls, federated workers, and evidence review into one operator workspace.</p>
          <div className="landing-actions">
            <Link className="button-link primary" href="/app">Open the workspace <span aria-hidden="true">→</span></Link>
            <a className="button-link secondary" href="#platform">Explore the platform</a>
          </div>
          <p className="landing-note">Research and operations tooling. A passing software check does not establish physical safety or field readiness.</p>
        </div>
        <div className="landing-visual" aria-label="WorldOS evidence and runtime flow illustration" role="img">
          <div className="orbit orbit-one" /><div className="orbit orbit-two" />
          <div className="world-node center-node"><span>WORLD</span><strong>MODEL</strong></div>
          <div className="world-node node-sim"><span>01 / SIM</span><strong>Compare</strong></div>
          <div className="world-node node-run"><span>02 / RUN</span><strong>Observe</strong></div>
          <div className="world-node node-proof"><span>03 / PROOF</span><strong>Review</strong></div>
          <div className="visual-caption">SIMULATE <i>→</i> OPERATE <i>→</i> REVIEW</div>
        </div>
      </section>
      <section className="landing-strip" aria-label="Platform principles">
        <span>Versioned workers</span><span>Evidence-bound decisions</span><span>Explicit operational limits</span>
      </section>
      <section id="platform" className="landing-platform">
        <div className="landing-section-title"><span className="eyebrow">One operating surface</span><h2>Move from model output to reviewable action.</h2><p>Each surface makes its inputs, status, and evidence available to the people operating the system.</p></div>
        <div className="capability-grid">{capabilities.map((item) => <article className="capability" key={item.number}><span className="capability-number">{item.number}</span><h3>{item.title}</h3><p>{item.copy}</p><Link href={item.href}>{item.label} <span aria-hidden="true">↗</span></Link></article>)}</div>
      </section>
      <section className="landing-footer-cta"><div><span className="eyebrow">Start with the evidence</span><h2>See what the system knows—and what it does not.</h2></div><Link className="button-link primary" href="/app">Enter WorldOS <span aria-hidden="true">→</span></Link></section>
      <footer className="landing-footer"><Link href="/">WorldOS</Link><span>Operational evidence stays scoped to what was actually checked.</span><Link href="/review">Meaning review</Link></footer>
    </>
  );
}

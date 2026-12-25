#!/usr/bin/env python3
"""Deterministic renderer for the WorldOS Platform Architecture & Field Direction Suite.

Reads content/worldos-platform-canonical.md and generates 5 synchronized outputs:
  1. whitepaper/worldos-platform-architecture-whitepaper.md
  2. slides/worldos-conference-keynote-deck.md
  3. docs/showcase/index.html
  4. docs/showcase/whitepaper.html
  5. docs/showcase/deck.html
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CANONICAL_PATH = ROOT / "content" / "worldos-platform-canonical.md"

OUT_WHITEPAPER_MD = ROOT / "whitepaper" / "worldos-platform-architecture-whitepaper.md"
OUT_DECK_MD = ROOT / "slides" / "worldos-conference-keynote-deck.md"
OUT_INDEX_HTML = ROOT / "docs" / "showcase" / "index.html"
OUT_WHITEPAPER_HTML = ROOT / "docs" / "showcase" / "whitepaper.html"
OUT_DECK_HTML = ROOT / "docs" / "showcase" / "deck.html"


@dataclass
class Subsection:
    heading: str
    blocks: list[tuple[str, object]] = field(default_factory=list)


@dataclass
class Section:
    slug: str
    heading: str
    kicker: str
    deck_visual: str
    speaker_notes: str
    intro_blocks: list[tuple[str, object]] = field(default_factory=list)
    subsections: list[Subsection] = field(default_factory=list)


@dataclass
class CanonicalDoc:
    meta: dict[str, str]
    sections: list[Section]


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "section"


def parse_blocks(lines: list[str]) -> list[tuple[str, object]]:
    """Parse markdown lines into ('p', text), ('ul', [items]), ('ol', [items])."""
    blocks: list[tuple[str, object]] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i].strip()
        if not line or line.startswith("<!--"):
            i += 1
            continue
        if re.match(r"^[-*]\s+", line):
            items: list[str] = []
            while i < n and re.match(r"^[-*]\s+", lines[i].strip()):
                items.append(re.sub(r"^[-*]\s+", "", lines[i].strip()))
                i += 1
            blocks.append(("ul", items))
            continue
        if re.match(r"^\d+\.\s+", line):
            items = []
            while i < n and re.match(r"^\d+\.\s+", lines[i].strip()):
                items.append(re.sub(r"^\d+\.\s+", "", lines[i].strip()))
                i += 1
            blocks.append(("ol", items))
            continue
        para_lines: list[str] = []
        while i < n:
            cur = lines[i].strip()
            if not cur or cur.startswith("<!--") or re.match(r"^[-*]\s+", cur) or re.match(r"^\d+\.\s+", cur):
                break
            para_lines.append(cur)
            i += 1
        if para_lines:
            blocks.append(("p", " ".join(para_lines)))
    return blocks


def parse_canonical(path: Path) -> CanonicalDoc:
    raw = path.read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    body = raw
    if raw.startswith("---\n"):
        end = raw.find("\n---\n", 4)
        if end != -1:
            fm = raw[4:end]
            body = raw[end + 5 :]
            for line in fm.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip().strip('"')

    sections: list[Section] = []
    parts = re.split(r"(?m)^##\s+", body)
    for part in parts[1:]:
        lines = part.splitlines()
        heading = lines[0].strip()
        rest = lines[1:]

        kicker = "WORLDOS ARCHITECTURE"
        deck_visual = ""
        speaker_notes = ""
        filtered: list[str] = []
        for ln in rest:
            m_k = re.match(r"^\s*<!--\s*slide_kicker:\s*(.+?)\s*-->\s*$", ln)
            m_v = re.match(r"^\s*<!--\s*deck_visual:\s*(.+?)\s*-->\s*$", ln)
            m_n = re.match(r"^\s*<!--\s*speaker_notes:\s*(.+?)\s*-->\s*$", ln)
            if m_k:
                kicker = m_k.group(1).strip()
            elif m_v:
                deck_visual = m_v.group(1).strip()
            elif m_n:
                speaker_notes = m_n.group(1).strip()
            else:
                filtered.append(ln)

        sub_parts = re.split(r"(?m)^###\s+", "\n".join(filtered))
        intro_blocks = parse_blocks(sub_parts[0].splitlines())
        subsections: list[Subsection] = []
        for sp in sub_parts[1:]:
            slines = sp.splitlines()
            sh = slines[0].strip()
            sblocks = parse_blocks(slines[1:])
            subsections.append(Subsection(heading=sh, blocks=sblocks))

        sections.append(
            Section(
                slug=slugify(heading),
                heading=heading,
                kicker=kicker,
                deck_visual=deck_visual,
                speaker_notes=speaker_notes,
                intro_blocks=intro_blocks,
                subsections=subsections,
            )
        )

    return CanonicalDoc(meta=meta, sections=sections)


def inline_md_to_html(text: str) -> str:
    escaped = html.escape(text)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", escaped)
    return escaped


def blocks_to_html(blocks: list[tuple[str, object]]) -> str:
    out: list[str] = []
    for kind, content in blocks:
        if kind == "p":
            out.append(f"<p>{inline_md_to_html(str(content))}</p>")
        elif kind == "ul":
            lis = "".join(f"<li>{inline_md_to_html(item)}</li>" for item in content)  # type: ignore[arg-type]
            out.append(f"<ul>{lis}</ul>")
        elif kind == "ol":
            lis = "".join(f"<li>{inline_md_to_html(item)}</li>" for item in content)  # type: ignore[arg-type]
            out.append(f"<ol>{lis}</ol>")
    return "\n".join(out)


def blocks_to_md(blocks: list[tuple[str, object]]) -> str:
    out: list[str] = []
    for kind, content in blocks:
        if kind == "p":
            out.append(str(content))
        elif kind == "ul":
            out.append("\n".join(f"- {item}" for item in content))  # type: ignore[arg-type]
        elif kind == "ol":
            out.append("\n".join(f"{idx}. {item}" for idx, item in enumerate(content, 1)))  # type: ignore[arg-type]
    return "\n\n".join(out)


# ---------------------------------------------------------------------------
# 4 Handcrafted, Zero-Overlap Inline Sense-to-Silicon SVGs
# Approved Palette Only:
#   #3a2e26 (espresso), #9a4a22 (rust), #e3b98f (peach), #cdbfa9 (warm stone),
#   #fbf7f0 (paper), #ece4d5 (sand), #2b2622 (ink), #5a5047 (muted), #d9cdba (line)
# ---------------------------------------------------------------------------

SVG_CHAIN = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 440" role="img" aria-labelledby="svg-chain-title svg-chain-desc" class="s2s-svg">
  <title id="svg-chain-title">End-to-End Auditable Deployment Chain</title>
  <desc id="svg-chain-desc">Eight locked stages from frozen job definition through prediction, smallest physical trial, real observation, safety checks, signed receipt, live monitoring, and automatic rollback, backed by three hard separations.</desc>
  <defs>
    <marker id="arr-chain" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#3a2e26"/>
    </marker>
    <marker id="arr-rust" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#9a4a22"/>
    </marker>
  </defs>
  <rect x="0" y="0" width="960" height="440" rx="6" fill="#fbf7f0" stroke="#d9cdba" stroke-width="1.5"/>
  <text x="28" y="34" font-family="IBM Plex Sans Condensed, sans-serif" font-size="12" font-weight="600" letter-spacing="1.6" fill="#9a4a22">LOCKED RELEASE CHAIN</text>
  <text x="28" y="58" font-family="Fraunces, Georgia, serif" font-size="20" font-weight="600" fill="#2b2622">Every Policy Change Travels One Unbroken, Auditable Path</text>

  <!-- Row 1: Stages 1 to 4 -->
  <g>
    <rect x="28" y="84" width="206" height="92" rx="5" fill="#ece4d5" stroke="#3a2e26" stroke-width="1.4"/>
    <text x="42" y="106" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#9a4a22">FROZEN JOB</text>
    <text x="42" y="128" font-family="Fraunces, Georgia, serif" font-size="14" font-weight="600" fill="#2b2622">Lock Task &amp; Reset</text>
    <text x="42" y="148" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#5a5047">Pin candidate, baseline,</text>
    <text x="42" y="164" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#5a5047">and object layout first.</text>

    <line x1="234" y1="130" x2="258" y2="130" stroke="#3a2e26" stroke-width="1.8" marker-end="url(#arr-chain)"/>

    <rect x="262" y="84" width="206" height="92" rx="5" fill="#ece4d5" stroke="#3a2e26" stroke-width="1.4"/>
    <text x="276" y="106" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#9a4a22">PRIOR FORECAST</text>
    <text x="276" y="128" font-family="Fraunces, Georgia, serif" font-size="14" font-weight="600" fill="#2b2622">Predict Before Acting</text>
    <text x="276" y="148" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#5a5047">Record expected risk</text>
    <text x="276" y="164" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#5a5047">and keep it uneditable.</text>

    <line x1="468" y1="130" x2="492" y2="130" stroke="#3a2e26" stroke-width="1.8" marker-end="url(#arr-chain)"/>

    <rect x="496" y="84" width="206" height="92" rx="5" fill="#e3b98f" stroke="#9a4a22" stroke-width="1.6"/>
    <text x="510" y="106" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#3a2e26">SMALLEST TRIAL</text>
    <text x="510" y="128" font-family="Fraunces, Georgia, serif" font-size="14" font-weight="600" fill="#2b2622">Pick Decisive Test</text>
    <text x="510" y="148" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#2b2622">Choose cheapest real run</text>
    <text x="510" y="164" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#2b2622">that settles the doubt.</text>

    <line x1="702" y1="130" x2="726" y2="130" stroke="#3a2e26" stroke-width="1.8" marker-end="url(#arr-chain)"/>

    <rect x="730" y="84" width="202" height="92" rx="5" fill="#ece4d5" stroke="#3a2e26" stroke-width="1.4"/>
    <text x="744" y="106" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#9a4a22">REAL OBSERVATION</text>
    <text x="744" y="128" font-family="Fraunces, Georgia, serif" font-size="14" font-weight="600" fill="#2b2622">Matched Floor Pair</text>
    <text x="744" y="148" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#5a5047">Bind physical count and</text>
    <text x="744" y="164" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#5a5047">time to the prior forecast.</text>
  </g>

  <!-- Connector down from Stage 4 to Stage 5 -->
  <path d="M 831 176 L 831 206 L 131 206 L 131 224" fill="none" stroke="#3a2e26" stroke-width="1.6" marker-end="url(#arr-chain)"/>

  <!-- Row 2: Stages 5 to 8 -->
  <g>
    <rect x="28" y="228" width="206" height="92" rx="5" fill="#ece4d5" stroke="#3a2e26" stroke-width="1.4"/>
    <text x="42" y="250" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#9a4a22">SAFETY &amp; SUPPORT</text>
    <text x="42" y="272" font-family="Fraunces, Georgia, serif" font-size="14" font-weight="600" fill="#2b2622">Verify Hard Bounds</text>
    <text x="42" y="292" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#5a5047">Check stopping margin</text>
    <text x="42" y="308" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#5a5047">and operating coverage.</text>

    <line x1="234" y1="274" x2="258" y2="274" stroke="#3a2e26" stroke-width="1.8" marker-end="url(#arr-chain)"/>

    <rect x="262" y="228" width="206" height="92" rx="5" fill="#3a2e26" stroke="#3a2e26" stroke-width="1.4"/>
    <text x="276" y="250" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#e3b98f">SIGNED RECEIPT</text>
    <text x="276" y="272" font-family="Fraunces, Georgia, serif" font-size="14" font-weight="600" fill="#fbf7f0">Evidence Passport</text>
    <text x="276" y="292" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#ece4d5">Seal every stage hash</text>
    <text x="276" y="308" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#ece4d5">into one verifiable chain.</text>

    <line x1="468" y1="274" x2="492" y2="274" stroke="#3a2e26" stroke-width="1.8" marker-end="url(#arr-chain)"/>

    <rect x="496" y="228" width="206" height="92" rx="5" fill="#ece4d5" stroke="#3a2e26" stroke-width="1.4"/>
    <text x="510" y="250" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#9a4a22">LIVE MONITORING</text>
    <text x="510" y="272" font-family="Fraunces, Georgia, serif" font-size="14" font-weight="600" fill="#2b2622">Watch Active Cells</text>
    <text x="510" y="292" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#5a5047">Track real interventions</text>
    <text x="510" y="308" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#5a5047">and error drift by site.</text>

    <line x1="702" y1="274" x2="726" y2="274" stroke="#9a4a22" stroke-width="1.8" marker-end="url(#arr-rust)"/>

    <rect x="730" y="228" width="202" height="92" rx="5" fill="#fbf7f0" stroke="#9a4a22" stroke-width="2"/>
    <text x="744" y="250" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#9a4a22">AUTO ROLLBACK</text>
    <text x="744" y="272" font-family="Fraunces, Georgia, serif" font-size="14" font-weight="600" fill="#2b2622">Halt &amp; Re-Verify</text>
    <text x="744" y="292" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#5a5047">Stop on slip; require fresh</text>
    <text x="744" y="308" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#5a5047">post-halt physical pairs.</text>
  </g>

  <!-- Bottom Bar: Three Separations -->
  <rect x="28" y="346" width="904" height="72" rx="5" fill="#ece4d5" stroke="#cdbfa9" stroke-width="1.2"/>
  <text x="44" y="368" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" letter-spacing="1.2" fill="#3a2e26">THREE HARD SEPARATIONS ENFORCED ACROSS EVERY STAGE</text>
  <text x="44" y="392" font-family="Source Serif 4, Georgia, serif" font-size="12.5" fill="#2b2622">Simulated Runs ≠ Physical Outcomes</text>
  <line x1="322" y1="376" x2="322" y2="404" stroke="#cdbfa9" stroke-width="1.2"/>
  <text x="342" y="392" font-family="Source Serif 4, Georgia, serif" font-size="12.5" fill="#2b2622">Software Readiness ≠ Field Readiness</text>
  <line x1="636" y1="376" x2="636" y2="404" stroke="#cdbfa9" stroke-width="1.2"/>
  <text x="656" y="392" font-family="Source Serif 4, Georgia, serif" font-size="12.5" fill="#2b2622">Sealed File Hash ≠ Physical Truth</text>
</svg>"""

SVG_BLOCKS = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 470" role="img" aria-labelledby="svg-blocks-title svg-blocks-desc" class="s2s-svg">
  <title id="svg-blocks-title">Reusable Modular Building Blocks Architecture Map</title>
  <desc id="svg-blocks-desc">Ten modular WorldOS building blocks organized into three clean tiers: Preparation and Scoring, Physical Verification and Live Control, and Certification and Governance.</desc>
  <defs>
    <marker id="arr-blk" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#3a2e26"/>
    </marker>
  </defs>
  <rect x="0" y="0" width="960" height="470" rx="6" fill="#fbf7f0" stroke="#d9cdba" stroke-width="1.5"/>
  <text x="28" y="34" font-family="IBM Plex Sans Condensed, sans-serif" font-size="12" font-weight="600" letter-spacing="1.6" fill="#9a4a22">REUSABLE MODULAR BUILDING BLOCKS</text>
  <text x="28" y="58" font-family="Fraunces, Georgia, serif" font-size="20" font-weight="600" fill="#2b2622">Ten Narrow-Contract Blocks Wired With One-Way Authority</text>

  <!-- Tier 1: Preparation & Scoring (4 blocks) -->
  <rect x="28" y="76" width="904" height="110" rx="5" fill="#ece4d5" stroke="#cdbfa9" stroke-width="1.2"/>
  <text x="44" y="97" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" letter-spacing="1.2" fill="#5a5047">TIER ONE · SOFTWARE PREPARATION &amp; SCORING</text>

  <rect x="44" y="108" width="206" height="66" rx="4" fill="#fbf7f0" stroke="#3a2e26" stroke-width="1.2"/>
  <text x="56" y="130" font-family="Fraunces, Georgia, serif" font-size="13" font-weight="600" fill="#2b2622">Counterfactual Simulator</text>
  <text x="56" y="148" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">3D-anchored what-if tests</text>
  <text x="56" y="163" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">before moving hardware.</text>

  <rect x="264" y="108" width="206" height="66" rx="4" fill="#fbf7f0" stroke="#3a2e26" stroke-width="1.2"/>
  <text x="276" y="130" font-family="Fraunces, Georgia, serif" font-size="13" font-weight="600" fill="#2b2622">Executable Rules</text>
  <text x="276" y="148" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Locked-room state machines</text>
  <text x="276" y="163" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">for dry-run invariant checks.</text>

  <rect x="484" y="108" width="206" height="66" rx="4" fill="#fbf7f0" stroke="#3a2e26" stroke-width="1.2"/>
  <text x="496" y="130" font-family="Fraunces, Georgia, serif" font-size="13" font-weight="600" fill="#2b2622">TruthBench Evaluation</text>
  <text x="496" y="148" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Four separate physics, control,</text>
  <text x="496" y="163" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">3D, and task-outcome axes.</text>

  <rect x="704" y="108" width="212" height="66" rx="4" fill="#fbf7f0" stroke="#3a2e26" stroke-width="1.2"/>
  <text x="716" y="130" font-family="Fraunces, Georgia, serif" font-size="13" font-weight="600" fill="#2b2622">Worker Routing</text>
  <text x="716" y="148" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Revision-pinned read-only jobs;</text>
  <text x="716" y="163" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">remote actuation rejected.</text>

  <line x1="480" y1="186" x2="480" y2="206" stroke="#3a2e26" stroke-width="1.8" marker-end="url(#arr-blk)"/>

  <!-- Tier 2: Physical Verification & Live Control (3 blocks) -->
  <rect x="28" y="210" width="904" height="110" rx="5" fill="#e3b98f" stroke="#9a4a22" stroke-width="1.4"/>
  <text x="44" y="231" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" letter-spacing="1.2" fill="#3a2e26">TIER TWO · PHYSICAL VERIFICATION &amp; LIVE CONTROL</text>

  <rect x="44" y="242" width="280" height="66" rx="4" fill="#fbf7f0" stroke="#9a4a22" stroke-width="1.3"/>
  <text x="58" y="264" font-family="Fraunces, Georgia, serif" font-size="13.5" font-weight="600" fill="#2b2622">Smallest-Trial Picker</text>
  <text x="58" y="282" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Selects cheapest matched physical run</text>
  <text x="58" y="297" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">capable of changing the release verdict.</text>

  <rect x="340" y="242" width="280" height="66" rx="4" fill="#fbf7f0" stroke="#9a4a22" stroke-width="1.3"/>
  <text x="354" y="264" font-family="Fraunces, Georgia, serif" font-size="13.5" font-weight="600" fill="#2b2622">Residual Diagnosis</text>
  <text x="354" y="282" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Pairs prior forecast against real outcome</text>
  <text x="354" y="297" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">to build permanent regression checks.</text>

  <rect x="636" y="242" width="280" height="66" rx="4" fill="#3a2e26" stroke="#3a2e26" stroke-width="1.3"/>
  <text x="650" y="264" font-family="Fraunces, Georgia, serif" font-size="13.5" font-weight="600" fill="#fbf7f0">Safety-Bounded Runtime</text>
  <text x="650" y="282" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#ece4d5">Fast local motor commands fenced by</text>
  <text x="650" y="297" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#ece4d5">stopping margin and safe-stop override.</text>

  <line x1="480" y1="320" x2="480" y2="340" stroke="#3a2e26" stroke-width="1.8" marker-end="url(#arr-blk)"/>

  <!-- Tier 3: Certification & Governance (3 blocks) -->
  <rect x="28" y="344" width="904" height="110" rx="5" fill="#ece4d5" stroke="#cdbfa9" stroke-width="1.2"/>
  <text x="44" y="365" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" letter-spacing="1.2" fill="#5a5047">TIER THREE · CERTIFICATION, ROLLBACK &amp; HUMAN GOVERNANCE</text>

  <rect x="44" y="376" width="280" height="66" rx="4" fill="#fbf7f0" stroke="#3a2e26" stroke-width="1.2"/>
  <text x="58" y="398" font-family="Fraunces, Georgia, serif" font-size="13.5" font-weight="600" fill="#2b2622">Evidence Passports &amp; Chain</text>
  <text x="58" y="416" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Tamper-evident content-addressed link</text>
  <text x="58" y="431" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">from job definition to release verdict.</text>

  <rect x="340" y="376" width="280" height="66" rx="4" fill="#fbf7f0" stroke="#3a2e26" stroke-width="1.2"/>
  <text x="354" y="398" font-family="Fraunces, Georgia, serif" font-size="13.5" font-weight="600" fill="#2b2622">Fleet Rollout &amp; Auto-Rollback</text>
  <text x="354" y="416" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Halts slipping sites and requires fresh</text>
  <text x="354" y="431" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">post-rollback pairs before resuming.</text>

  <rect x="636" y="376" width="280" height="66" rx="4" fill="#fbf7f0" stroke="#3a2e26" stroke-width="1.2"/>
  <text x="650" y="398" font-family="Fraunces, Georgia, serif" font-size="13.5" font-weight="600" fill="#2b2622">Human Meaning Review Gate</text>
  <text x="650" y="416" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Append-only Accept / Revise / Reject</text>
  <text x="650" y="431" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">ledger; never overrides technical gates.</text>
</svg>"""

SVG_SECURITY = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 450" role="img" aria-labelledby="svg-sec-title svg-sec-desc" class="s2s-svg">
  <title id="svg-sec-title">Production Security Perimeter and Honest Proof Boundary</title>
  <desc id="svg-sec-desc">Network topology showing browser traffic passing through a same-origin proxy and operator identity gateway before reaching the private backend, alongside the explicit boundary between software checks and NOT_RUN live hardware proof.</desc>
  <defs>
    <marker id="arr-sec" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#3a2e26"/>
    </marker>
    <marker id="arr-sec-rust" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#9a4a22"/>
    </marker>
  </defs>
  <rect x="0" y="0" width="960" height="450" rx="6" fill="#fbf7f0" stroke="#d9cdba" stroke-width="1.5"/>
  <text x="28" y="34" font-family="IBM Plex Sans Condensed, sans-serif" font-size="12" font-weight="600" letter-spacing="1.6" fill="#9a4a22">PRODUCTION SECURITY &amp; HONEST PROOF BOUNDARY</text>
  <text x="28" y="58" font-family="Fraunces, Georgia, serif" font-size="20" font-weight="600" fill="#2b2622">Zero Browser Write Keys · Private Backend · Explicit Field Limits</text>

  <!-- Top Security Perimeter Flow -->
  <rect x="28" y="80" width="184" height="128" rx="5" fill="#ece4d5" stroke="#3a2e26" stroke-width="1.3"/>
  <text x="42" y="102" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#5a5047">PUBLIC EDGE</text>
  <text x="42" y="124" font-family="Fraunces, Georgia, serif" font-size="14" font-weight="600" fill="#2b2622">Browser Cockpit</text>
  <text x="42" y="146" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#5a5047">Landing page and</text>
  <text x="42" y="162" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#5a5047">operator views.</text>
  <text x="42" y="186" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#9a4a22">NO WRITE KEYS HELD</text>

  <line x1="212" y1="144" x2="244" y2="144" stroke="#3a2e26" stroke-width="1.8" marker-end="url(#arr-sec)"/>

  <rect x="248" y="80" width="218" height="128" rx="5" fill="#e3b98f" stroke="#9a4a22" stroke-width="1.6"/>
  <text x="262" y="102" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#3a2e26">OPERATOR GATEWAY</text>
  <text x="262" y="124" font-family="Fraunces, Georgia, serif" font-size="14" font-weight="600" fill="#2b2622">Identity &amp; Proxy</text>
  <text x="262" y="146" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#2b2622">Authenticates user,</text>
  <text x="262" y="162" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#2b2622">proxies same-origin,</text>
  <text x="262" y="178" font-family="Source Serif 4, Georgia, serif" font-size="12" fill="#2b2622">injects write token.</text>
  <text x="262" y="198" font-family="IBM Plex Sans Condensed, sans-serif" font-size="10.5" font-weight="600" fill="#3a2e26">LOOPBACK UPSTREAM ONLY</text>

  <line x1="466" y1="144" x2="500" y2="144" stroke="#9a4a22" stroke-width="1.8" marker-end="url(#arr-sec-rust)"/>

  <!-- Private Network Box -->
  <rect x="504" y="76" width="428" height="136" rx="6" fill="#3a2e26" stroke="#3a2e26" stroke-width="1.5"/>
  <text x="520" y="98" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" letter-spacing="1.2" fill="#e3b98f">PRIVATE NETWORK · NEVER ON PUBLIC INTERNET</text>

  <rect x="520" y="110" width="186" height="86" rx="4" fill="#fbf7f0" stroke="#cdbfa9" stroke-width="1.2"/>
  <text x="532" y="132" font-family="Fraunces, Georgia, serif" font-size="13.5" font-weight="600" fill="#2b2622">Backend Service</text>
  <text x="532" y="150" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Fail-closed readiness,</text>
  <text x="532" y="166" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">server-side auth check,</text>
  <text x="532" y="182" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">local safety fences.</text>

  <rect x="724" y="110" width="192" height="86" rx="4" fill="#ece4d5" stroke="#cdbfa9" stroke-width="1.2"/>
  <text x="736" y="132" font-family="Fraunces, Georgia, serif" font-size="13.5" font-weight="600" fill="#2b2622">Data &amp; Streams</text>
  <text x="736" y="150" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Production database,</text>
  <text x="736" y="166" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">content-addressed chain,</text>
  <text x="736" y="182" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">telemetry event bus.</text>

  <!-- Bottom Split: Honest Proof Boundary -->
  <rect x="28" y="238" width="440" height="190" rx="5" fill="#ece4d5" stroke="#3a2e26" stroke-width="1.3"/>
  <text x="46" y="262" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11.5" font-weight="600" letter-spacing="1.2" fill="#3a2e26">PROVEN BY LOCAL &amp; SYNTHETIC CHECKS</text>
  <text x="46" y="290" font-family="Source Serif 4, Georgia, serif" font-size="13" fill="#2b2622">• Schemas, unit conversions, and transactions match</text>
  <text x="46" y="316" font-family="Source Serif 4, Georgia, serif" font-size="13" fill="#2b2622">• Fail-closed auth and revision mismatches block writes</text>
  <text x="46" y="342" font-family="Source Serif 4, Georgia, serif" font-size="13" fill="#2b2622">• Cryptographic artifact chains verify end to end</text>
  <text x="46" y="368" font-family="Source Serif 4, Georgia, serif" font-size="13" fill="#2b2622">• Single-host worker failover routes cleanly on halt</text>
  <text x="46" y="402" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#5a5047">SCOPE: SOFTWARE MECHANICS ONLY</text>

  <rect x="492" y="238" width="440" height="190" rx="5" fill="#fbf7f0" stroke="#9a4a22" stroke-width="1.8"/>
  <text x="510" y="262" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11.5" font-weight="600" letter-spacing="1.2" fill="#9a4a22">REMAINS NOT_RUN UNTIL REAL INPUTS EXIST</text>
  <text x="510" y="290" font-family="Source Serif 4, Georgia, serif" font-size="13" fill="#2b2622">• Operator-owned user identity, roles, and rotation</text>
  <text x="510" y="316" font-family="Source Serif 4, Georgia, serif" font-size="13" fill="#2b2622">• Multi-host worker network isolation and throughput</text>
  <text x="510" y="342" font-family="Source Serif 4, Georgia, serif" font-size="13" fill="#2b2622">• Consented, representative partner robot floor trials</text>
  <text x="510" y="368" font-family="Source Serif 4, Georgia, serif" font-size="13" fill="#2b2622">• Reconciled billing cost and independent human review</text>
  <text x="510" y="402" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#9a4a22">SCOPE: FIELD READINESS &amp; PHYSICAL TRUTH</text>
</svg>"""

SVG_TRENDS = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 460" role="img" aria-labelledby="svg-trends-title svg-trends-desc" class="s2s-svg">
  <title id="svg-trends-title">World Models and Physical Robotics Five-Year Trajectory (2026 to 2031)</title>
  <desc id="svg-trends-desc">Six structural shifts reshaping world models from 2026 to 2031, moving from fragile video prediction toward compact action models, persistent 3D/4D memory, fast flow shortcuts, dual-speed control, executable verification, and durable audit layers.</desc>
  <rect x="0" y="0" width="960" height="460" rx="6" fill="#fbf7f0" stroke="#d9cdba" stroke-width="1.5"/>
  <text x="28" y="34" font-family="IBM Plex Sans Condensed, sans-serif" font-size="12" font-weight="600" letter-spacing="1.6" fill="#9a4a22">FIVE-YEAR FIELD DIRECTION (2026–2031)</text>
  <text x="28" y="58" font-family="Fraunces, Georgia, serif" font-size="20" font-weight="600" fill="#2b2622">From Pretty Video Clips to Verifiable, Real-Time Physical Control</text>

  <!-- Column headers -->
  <text x="28" y="90" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#5a5047">STRUCTURAL SHIFT</text>
  <text x="360" y="90" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#5a5047">2026 BASELINE</text>
  <text x="595" y="90" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#5a5047">2028 TRANSITION</text>
  <text x="820" y="90" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#9a4a22">2031 STANDARD</text>
  <line x1="28" y1="98" x2="932" y2="98" stroke="#cdbfa9" stroke-width="1.2"/>

  <!-- Vertical gridlines -->
  <line x1="360" y1="104" x2="360" y2="432" stroke="#d9cdba" stroke-width="1" stroke-dasharray="3,4"/>
  <line x1="595" y1="104" x2="595" y2="432" stroke="#d9cdba" stroke-width="1" stroke-dasharray="3,4"/>
  <line x1="820" y1="104" x2="820" y2="432" stroke="#cdbfa9" stroke-width="1.2" stroke-dasharray="3,4"/>

  <!-- Row 1 -->
  <text x="28" y="132" font-family="Fraunces, Georgia, serif" font-size="13.5" font-weight="600" fill="#2b2622">Compact Action Predictors</text>
  <text x="28" y="149" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Drop irrelevant background pixels</text>
  <rect x="360" y="124" width="460" height="16" rx="8" fill="#ece4d5" stroke="#cdbfa9" stroke-width="1"/>
  <rect x="360" y="124" width="320" height="16" rx="8" fill="#e3b98f"/>
  <circle cx="680" cy="132" r="6" fill="#3a2e26"/>
  <text x="832" y="136" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#3a2e26">STATE-FIRST</text>

  <!-- Row 2 -->
  <text x="28" y="186" font-family="Fraunces, Georgia, serif" font-size="13.5" font-weight="600" fill="#2b2622">Persistent 3D/4D Memory</text>
  <text x="28" y="203" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Close full-turn camera drift</text>
  <rect x="360" y="178" width="460" height="16" rx="8" fill="#ece4d5" stroke="#cdbfa9" stroke-width="1"/>
  <rect x="360" y="178" width="355" height="16" rx="8" fill="#e3b98f"/>
  <circle cx="715" cy="186" r="6" fill="#3a2e26"/>
  <text x="832" y="190" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#3a2e26">METRIC LOCK</text>

  <!-- Row 3 -->
  <text x="28" y="240" font-family="Fraunces, Georgia, serif" font-size="13.5" font-weight="600" fill="#2b2622">Self-Forcing &amp; Flow Jumps</text>
  <text x="28" y="257" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Cut sequential frame wait times</text>
  <rect x="360" y="232" width="460" height="16" rx="8" fill="#ece4d5" stroke="#cdbfa9" stroke-width="1"/>
  <rect x="360" y="232" width="390" height="16" rx="8" fill="#e3b98f"/>
  <circle cx="750" cy="240" r="6" fill="#3a2e26"/>
  <text x="832" y="244" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#3a2e26">FEW-STEP LIVE</text>

  <!-- Row 4 -->
  <text x="28" y="294" font-family="Fraunces, Georgia, serif" font-size="13.5" font-weight="600" fill="#2b2622">Dual-Speed World-Action</text>
  <text x="28" y="311" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Learn offline, act directly live</text>
  <rect x="360" y="286" width="460" height="16" rx="8" fill="#ece4d5" stroke="#cdbfa9" stroke-width="1"/>
  <rect x="360" y="286" width="415" height="16" rx="8" fill="#e3b98f"/>
  <circle cx="775" cy="294" r="6" fill="#3a2e26"/>
  <text x="832" y="298" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#3a2e26">UNBLOCKED ARM</text>

  <!-- Row 5 -->
  <text x="28" y="348" font-family="Fraunces, Georgia, serif" font-size="13.5" font-weight="600" fill="#2b2622">Executable Rule Verification</text>
  <text x="28" y="365" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#5a5047">Locked-room checks for safety jobs</text>
  <rect x="360" y="340" width="460" height="16" rx="8" fill="#ece4d5" stroke="#cdbfa9" stroke-width="1"/>
  <rect x="360" y="340" width="375" height="16" rx="8" fill="#e3b98f"/>
  <circle cx="735" cy="348" r="6" fill="#3a2e26"/>
  <text x="832" y="352" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#3a2e26">AUDITABLE CODE</text>

  <!-- Row 6: Highlighted Durable Value Layer -->
  <rect x="20" y="384" width="920" height="58" rx="5" fill="#ece4d5" stroke="#9a4a22" stroke-width="1.5"/>
  <text x="32" y="408" font-family="Fraunces, Georgia, serif" font-size="14" font-weight="600" fill="#9a4a22">Durable Platform Value Layer</text>
  <text x="32" y="426" font-family="Source Serif 4, Georgia, serif" font-size="11.5" fill="#2b2622">Audit chains, smallest-trial picker, rollback</text>
  <rect x="360" y="404" width="460" height="16" rx="8" fill="#fbf7f0" stroke="#9a4a22" stroke-width="1.2"/>
  <rect x="360" y="404" width="460" height="16" rx="8" fill="#9a4a22"/>
  <circle cx="820" cy="412" r="6.5" fill="#3a2e26"/>
  <text x="832" y="416" font-family="IBM Plex Sans Condensed, sans-serif" font-size="11" font-weight="600" fill="#9a4a22">COMPOUNDS</text>
</svg>"""

PLATES = {
    "plate_architecture": {
        "src": "assets/worldos_architecture_25d.jpg",
        "md_src": "../docs/showcase/assets/worldos_architecture_25d.jpg",
        "alt": "Isometric 2.5D architectural plate of the WorldOS auditable physical deployment chain from frozen job definition to live site monitoring and rollback.",
        "caption": "WorldOS end-to-end physical release chain: connecting frozen job definitions, prior forecasts, smallest physical trials, hard stopping fences, and sealed evidence passports.",
    },
    "plate_blocks": {
        "src": "assets/worldos_modular_blocks_25d.jpg",
        "md_src": "../docs/showcase/assets/worldos_modular_blocks_25d.jpg",
        "alt": "Isometric 2.5D architectural plate showing the ten reusable modular WorldOS building blocks wired cleanly across simulation, runtime control, and governance.",
        "caption": "Ten reusable modular building blocks: independent contracts for counterfactual testing, bounded live actuation, executable rules, fair multi-axis scoring, and fleet rollback.",
    },
}

SVGS = {
    "svg_chain": {
        "svg": SVG_CHAIN,
        "caption": "Every policy change travels through eight locked stages while enforcing three hard separations between simulation, software readiness, file seals, and physical truth.",
    },
    "svg_blocks": {
        "svg": SVG_BLOCKS,
        "caption": "Authority flows downward across three clean tiers so slow visual checks never block fast motor brakes and downstream monitors never edit upstream forecasts.",
    },
    "svg_security": {
        "svg": SVG_SECURITY,
        "caption": "Production network perimeter keeping write credentials server-side behind an operator identity gateway, paired with the explicit boundary between software checks and NOT_RUN field proof.",
    },
    "svg_trends": {
        "svg": SVG_TRENDS,
        "caption": "Six structural shifts moving physical robotics from pixel-heavy video generation toward compact action models, persistent 3D/4D memory, and durable verification platforms (2026–2031).",
    },
}


def render_figure_html(key: str) -> str:
    if key in PLATES:
        p = PLATES[key]
        return (
            f'<figure class="editorial-figure plate-figure">'
            f'<img src="{p["src"]}" alt="{html.escape(p["alt"])}" loading="lazy"/>'
            f'<figcaption>{html.escape(p["caption"])}</figcaption>'
            f"</figure>"
        )
    if key in SVGS:
        s = SVGS[key]
        return (
            f'<figure class="editorial-figure svg-figure">'
            f'{s["svg"]}'
            f'<figcaption>{html.escape(s["caption"])}</figcaption>'
            f"</figure>"
        )
    return ""


def render_whitepaper_md(doc: CanonicalDoc) -> str:
    lines = [
        "---",
        f'title: "{doc.meta.get("title", "WorldOS Platform Architecture")}"',
        f'subtitle: "{doc.meta.get("subtitle", "")}"',
        f'review_status: "{doc.meta.get("review_status", "draft_awaiting_meaning_review")}"',
        f'claims_allowed: {doc.meta.get("claims_allowed", "false")}',
        "---",
        "",
        f'# {doc.meta.get("title", "WorldOS Platform Architecture")}',
        "",
        f'> {doc.meta.get("subtitle", "")}',
        "",
        f'![{PLATES["plate_architecture"]["alt"]}]({PLATES["plate_architecture"]["md_src"]})',
        f'*{PLATES["plate_architecture"]["caption"]}*',
        "",
    ]

    for sec in doc.sections:
        lines.append(f"## {sec.heading}")
        lines.append("")
        if sec.intro_blocks:
            lines.append(blocks_to_md(sec.intro_blocks))
            lines.append("")
        if sec.deck_visual == "plate_blocks":
            lines.append(f'![{PLATES["plate_blocks"]["alt"]}]({PLATES["plate_blocks"]["md_src"]})')
            lines.append(f'*{PLATES["plate_blocks"]["caption"]}*')
            lines.append("")
        for sub in sec.subsections:
            lines.append(f"### {sub.heading}")
            lines.append("")
            lines.append(blocks_to_md(sub.blocks))
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def first_sentence(text: str) -> str:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return parts[0] if parts else text.strip()


def build_slides_data(doc: CanonicalDoc) -> list[dict[str, object]]:
    """Convert canonical sections into concise, high-impact conference slides."""
    slides: list[dict[str, object]] = []

    # Title Slide (no review_status/claims_allowed on Slide 1 main card)
    slides.append(
        {
            "is_title": True,
            "kicker": "WORLDOS PLATFORM & FIELD ARCHITECTURE",
            "heading": doc.meta.get("title", "WorldOS: Auditable Physical Release Architecture"),
            "subtitle": doc.meta.get("subtitle", ""),
            "bullets": [],
            "visual": "plate_architecture",
            "notes": (
                "Welcome everyone. Today we examine how robotics teams move from fragile video "
                "simulators to auditable factory-floor decisions, walk through ten reusable modular "
                "building blocks, draw an honest line between software checks and live hardware proof, "
                "and map where physical world models are heading between 2026 and 2031."
            ),
        }
    )

    for sec in doc.sections:
        if len(sec.subsections) == 10:
            # Split the 10 Modular Building Blocks cleanly across 2 focused slides (5 + 5)
            first_five = sec.subsections[:5]
            second_five = sec.subsections[5:]
            slides.append(
                {
                    "is_title": False,
                    "kicker": "REUSABLE MODULAR BLOCKS · SIMULATION TO DIAGNOSIS",
                    "heading": "Five Modular Blocks That Test, Fence, and Diagnose Before Hardware Moves",
                    "subtitle": first_sentence(str(sec.intro_blocks[0][1])) if sec.intro_blocks else "",
                    "bullets": [
                        f"**{sub.heading}:** {first_sentence(str(sub.blocks[0][1]))}"
                        for sub in first_five
                        if sub.blocks
                    ],
                    "visual": "plate_blocks",
                    "notes": sec.speaker_notes,
                }
            )
            slides.append(
                {
                    "is_title": False,
                    "kicker": "REUSABLE MODULAR BLOCKS · SELECTION TO GOVERNANCE",
                    "heading": "Five Modular Blocks That Pick Trials, Seal Chains, and Protect Live Fleets",
                    "subtitle": "Each block owns one narrow contract and connects to local or remote compute without tangling live actuation.",
                    "bullets": [
                        f"**{sub.heading}:** {first_sentence(str(sub.blocks[0][1]))}"
                        for sub in second_five
                        if sub.blocks
                    ],
                    "visual": "svg_blocks",
                    "notes": (
                        "These five blocks close the operational loop: picking the smallest decisive physical "
                        "trial, sealing content-addressed passports, enforcing automatic rollback on slipping "
                        "sites, routing read-only worker compute, and recording independent human Meaning Review."
                    ),
                }
            )
            continue

        bullets: list[str] = []
        subtitle = ""
        if sec.intro_blocks:
            for kind, content in sec.intro_blocks:
                if kind == "p" and not subtitle:
                    subtitle = first_sentence(str(content))
                elif kind in ("ol", "ul"):
                    for item in content:  # type: ignore[union-attr]
                        bullets.append(str(item))
        if sec.subsections:
            for sub in sec.subsections:
                if sub.blocks:
                    bkind, bval = sub.blocks[0]
                    if bkind == "p":
                        bullets.append(f"**{sub.heading}:** {first_sentence(str(bval))}")
                    elif bkind in ("ul", "ol"):
                        joined = "; ".join(first_sentence(str(x)) for x in bval[:2])  # type: ignore[index]
                        bullets.append(f"**{sub.heading}:** {joined}")
        elif not bullets and len(sec.intro_blocks) > 1:
            for kind, content in sec.intro_blocks[1:]:
                if kind == "p":
                    bullets.append(str(content))

        slides.append(
            {
                "is_title": False,
                "kicker": sec.kicker,
                "heading": sec.heading,
                "subtitle": subtitle,
                "bullets": bullets[:8],
                "visual": sec.deck_visual,
                "notes": sec.speaker_notes,
            }
        )

    return slides


def render_deck_md(doc: CanonicalDoc, slides: list[dict[str, object]]) -> str:
    lines = [
        "---",
        f'title: "{doc.meta.get("title", "WorldOS Keynote Deck")}"',
        f'review_status: "{doc.meta.get("review_status", "draft_awaiting_meaning_review")}"',
        f'claims_allowed: {doc.meta.get("claims_allowed", "false")}',
        "---",
        "",
    ]
    for idx, sl in enumerate(slides):
        if idx > 0:
            lines.append("---")
            lines.append("")
        lines.append(f'## {sl["heading"]}')
        lines.append("")
        if sl["subtitle"]:
            lines.append(f'> {sl["subtitle"]}')
            lines.append("")
        for b in sl["bullets"]:  # type: ignore[union-attr]
            lines.append(f"- {b}")
        if sl["bullets"]:
            lines.append("")
        vis = str(sl["visual"])
        if vis in PLATES:
            p = PLATES[vis]
            lines.append(f'![{p["alt"]}]({p["md_src"]})')
            lines.append(f'*{p["caption"]}*')
            lines.append("")
        elif vis in SVGS:
            lines.append(f'*Diagram: {SVGS[vis]["caption"]}*')
            lines.append("")
        if sl["notes"]:
            lines.append(f'**Speaker notes:** {sl["notes"]}')
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


SHARED_CSS = """
*, *::before, *::after { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  background: var(--page);
  color: var(--ink);
  font-family: var(--font-body);
  font-size: 17px;
  line-height: 1.65;
  -webkit-font-smoothing: antialiased;
}
a { color: var(--link); text-decoration-color: var(--line-strong); text-underline-offset: 3px; }
a:hover { color: var(--rust); text-decoration-color: var(--rust); }
code {
  font-family: var(--font-label);
  font-size: 0.92em;
  background: var(--sand);
  border: 1px solid var(--line);
  border-radius: 3px;
  padding: 1px 6px;
}
.site-header {
  position: sticky;
  top: 0;
  z-index: 40;
  background: var(--paper);
  border-bottom: 1px solid var(--line);
}
.site-header-inner {
  max-width: var(--wrap-research);
  margin: 0 auto;
  padding: 12px 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.brand {
  font-family: var(--font-display);
  font-weight: 700;
  font-size: 1.15rem;
  text-decoration: none;
  color: var(--ink);
  letter-spacing: -0.01em;
}
.brand span { color: var(--rust); }
.nav-links {
  display: flex;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
}
.nav-links a {
  font-family: var(--font-label);
  font-size: 0.92rem;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  text-decoration: none;
  color: var(--muted);
  padding: 4px 2px;
  border-bottom: 2px solid transparent;
}
.nav-links a[aria-current="page"],
.nav-links a:hover {
  color: var(--ink);
  border-bottom-color: var(--rust);
}
.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  font-family: var(--font-label);
  font-size: 0.9rem;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  padding: 9px 16px;
  border-radius: var(--radius-research);
  border: 1px solid var(--control-border);
  background: var(--paper);
  color: var(--ink);
  text-decoration: none;
  cursor: pointer;
}
.btn:hover { background: var(--sand); color: var(--ink); }
.btn-primary {
  background: var(--espresso);
  color: var(--on-espresso);
  border-color: var(--espresso);
}
.btn-primary:hover {
  background: var(--rust);
  border-color: var(--rust);
  color: var(--on-rust);
}
.btn-ghost {
  padding: 6px 12px;
  font-size: 0.82rem;
}
.kicker {
  font-family: var(--font-label);
  font-size: 0.82rem;
  font-weight: 600;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--rust);
  margin: 0 0 10px 0;
}
.editorial-figure {
  margin: 28px 0;
  padding: 16px;
  background: var(--paper);
  border: 1px solid var(--line);
  border-radius: var(--radius-research);
}
.editorial-figure img {
  display: block;
  width: 100%;
  height: auto;
  border-radius: 4px;
  border: 1px solid var(--line);
}
.s2s-svg {
  display: block;
  width: 100%;
  height: auto;
}
.editorial-figure figcaption {
  margin-top: 12px;
  font-family: var(--font-label);
  font-size: 0.88rem;
  line-height: 1.45;
  color: var(--muted);
}
.colophon {
  max-width: var(--wrap-research);
  margin: 56px auto 0 auto;
  padding: 20px 24px 36px 24px;
  border-top: 1px solid var(--line);
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  font-family: var(--font-label);
  font-size: 0.82rem;
  color: var(--muted);
}
.colophon code {
  font-size: 0.82rem;
  padding: 1px 5px;
}
"""

THEME_SCRIPT = """
<script>
(function() {
  var root = document.documentElement;
  var saved = null;
  try { saved = localStorage.getItem('worldos-theme'); } catch (e) {}
  if (saved === 'dark' || saved === 'light') {
    root.setAttribute('data-theme', saved);
  }
  window.toggleTheme = function() {
    var cur = root.getAttribute('data-theme');
    if (!cur) {
      cur = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    }
    var next = cur === 'dark' ? 'light' : 'dark';
    root.setAttribute('data-theme', next);
    try { localStorage.setItem('worldos-theme', next); } catch (e) {}
  };
})();
</script>
"""


def render_index_html(doc: CanonicalDoc) -> str:
    sec_by_visual = {s.deck_visual: s for s in doc.sections}
    blocks_sec = next((s for s in doc.sections if len(s.subsections) == 10), None)
    sep_sec = doc.sections[1] if len(doc.sections) > 1 else None
    trends_sec = next((s for s in doc.sections if s.deck_visual == "svg_trends"), None)

    sep_cards = ""
    if sep_sec:
        for sub in sep_sec.subsections:
            desc = inline_md_to_html(str(sub.blocks[0][1])) if sub.blocks else ""
            sep_cards += (
                f'<article class="card">'
                f'<h3>{html.escape(sub.heading)}</h3>'
                f'<p>{desc}</p>'
                f"</article>"
            )

    block_cards = ""
    if blocks_sec:
        for sub in blocks_sec.subsections:
            desc = inline_md_to_html(str(sub.blocks[0][1])) if sub.blocks else ""
            block_cards += (
                f'<article class="card card-compact">'
                f'<h3>{html.escape(sub.heading)}</h3>'
                f'<p>{desc}</p>'
                f"</article>"
            )

    trend_cards = ""
    if trends_sec:
        for sub in trends_sec.subsections:
            desc = inline_md_to_html(str(sub.blocks[0][1])) if sub.blocks else ""
            trend_cards += (
                f'<article class="card card-compact">'
                f'<h3>{html.escape(sub.heading)}</h3>'
                f'<p>{desc}</p>'
                f"</article>"
            )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>WorldOS — Auditable Physical Release Architecture</title>
  <link rel="stylesheet" href="kit/tokens.css"/>
  <style>
{SHARED_CSS}
    .wrap {{
      max-width: var(--wrap-research);
      margin: 0 auto;
      padding: 0 24px;
    }}
    .hero {{
      padding: 52px 0 36px 0;
      border-bottom: 1px solid var(--line);
    }}
    .hero h1 {{
      font-family: var(--font-display);
      font-size: clamp(2.1rem, 4.2vw, 3.25rem);
      line-height: 1.12;
      letter-spacing: -0.02em;
      margin: 0 0 18px 0;
      max-width: 24ch;
    }}
    .hero-sub {{
      font-size: 1.18rem;
      color: var(--muted);
      max-width: 62ch;
      margin: 0 0 26px 0;
    }}
    .hero-actions {{
      display: flex;
      gap: 12px;
      flex-wrap: wrap;
      margin-bottom: 30px;
    }}
    .band {{
      padding: 44px 0;
      border-bottom: 1px solid var(--line);
    }}
    .band h2 {{
      font-family: var(--font-display);
      font-size: clamp(1.55rem, 2.8vw, 2.1rem);
      line-height: 1.2;
      margin: 0 0 14px 0;
    }}
    .band-lead {{
      color: var(--muted);
      max-width: 66ch;
      margin: 0 0 24px 0;
    }}
    .grid-3 {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 18px;
    }}
    .grid-2 {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(310px, 1fr));
      gap: 18px;
    }}
    .card {{
      background: var(--paper);
      border: 1px solid var(--line);
      border-top: 3px solid var(--espresso);
      border-radius: var(--radius-research);
      padding: 20px;
    }}
    .card-compact {{
      border-top-width: 2px;
      padding: 18px;
    }}
    .card h3 {{
      font-family: var(--font-display);
      font-size: 1.12rem;
      line-height: 1.28;
      margin: 0 0 8px 0;
      color: var(--ink);
    }}
    .card p {{
      margin: 0;
      font-size: 0.96rem;
      color: var(--muted);
    }}
  </style>
</head>
<body>
  <header class="site-header">
    <div class="site-header-inner">
      <a class="brand" href="index.html">World<span>OS</span></a>
      <nav class="nav-links" aria-label="Primary">
        <a href="index.html" aria-current="page">Overview</a>
        <a href="whitepaper.html">Whitepaper</a>
        <a href="deck.html">Keynote Deck</a>
        <button type="button" class="btn btn-ghost" onclick="toggleTheme()">Theme</button>
      </nav>
    </div>
  </header>

  <main class="wrap">
    <section class="hero">
      <p class="kicker">AUDITED PHYSICAL DEPLOYMENT ARCHITECTURE</p>
      <h1>{html.escape(doc.meta.get("title", "WorldOS Platform Architecture"))}</h1>
      <p class="hero-sub">{html.escape(doc.meta.get("subtitle", ""))}</p>
      <div class="hero-actions">
        <a class="btn btn-primary" href="whitepaper.html">Read the Whitepaper</a>
        <a class="btn" href="deck.html">Launch Interactive Keynote Deck</a>
      </div>
      {render_figure_html("plate_architecture")}
    </section>

    <section class="band" id="separations">
      <p class="kicker">EPISTEMIC DISCIPLINE</p>
      <h2>Three Separations That Prevent Teams from Fooling Themselves</h2>
      <p class="band-lead">Self-deception in robotics happens when virtual convenience borrows the label of physical proof. WorldOS separates every evidence type across its database, interface, and release gates.</p>
      <div class="grid-3">{sep_cards}</div>
      {render_figure_html("svg_chain")}
    </section>

    <section class="band" id="modular-blocks">
      <p class="kicker">REUSABLE MODULAR BUILDING BLOCKS</p>
      <h2>Ten Narrow-Contract Blocks Built to Outlast Any Single Model Checkpoint</h2>
      <p class="band-lead">Every block solves one physical-AI bottleneck with clear inputs, local deterministic fallbacks, and strict separation between read-only compute and live hardware actuation.</p>
      {render_figure_html("plate_blocks")}
      <div class="grid-2">{block_cards}</div>
      {render_figure_html("svg_blocks")}
    </section>

    <section class="band" id="security-boundary">
      <p class="kicker">PRODUCTION SECURITY &amp; HONEST PROOF BOUNDARY</p>
      <h2>Keeping Write Credentials Server-Side While Naming What Stays NOT_RUN</h2>
      <p class="band-lead">A same-origin proxy and operator-managed identity gateway keep the backend off the public internet, while readiness probes refuse to confuse passing software tests with live factory-floor clearance.</p>
      {render_figure_html("svg_security")}
    </section>

    <section class="band" id="field-direction">
      <p class="kicker">FIVE-YEAR FIELD TRAJECTORY (2026–2031)</p>
      <h2>Where World Models and Physical Robotics Are Heading</h2>
      <p class="band-lead">As raw video generators commoditize, durable operational value shifts into compact action predictors, persistent spatial memory, executable rules, and verified release chains.</p>
      {render_figure_html("svg_trends")}
      <div class="grid-2">{trend_cards}</div>
    </section>
  </main>

  <footer class="colophon">
    <span>WorldOS Architecture &amp; Field Direction Suite · Generated from <code>content/worldos-platform-canonical.md</code></span>
    <span><code>review_status: "{html.escape(doc.meta.get("review_status", "draft_awaiting_meaning_review"))}"</code> · <code>claims_allowed: {html.escape(doc.meta.get("claims_allowed", "false"))}</code></span>
  </footer>
  {THEME_SCRIPT}
</body>
</html>
"""


def render_whitepaper_html(doc: CanonicalDoc) -> str:
    toc_items = "\n".join(
        f'<li><a href="#{sec.slug}">{html.escape(sec.heading)}</a></li>'
        for sec in doc.sections
    )

    body_sections: list[str] = []
    inserted_visuals: set[str] = set()
    for idx, sec in enumerate(doc.sections):
        parts: list[str] = [
            f'<section class="wp-section" id="{sec.slug}">',
            f'<p class="kicker">{html.escape(sec.kicker)}</p>',
            f'<h2>{html.escape(sec.heading)}</h2>',
        ]
        if sec.intro_blocks:
            parts.append(blocks_to_html(sec.intro_blocks))

        # Embed matching visual cleanly once per section
        vis = sec.deck_visual
        if vis and vis not in inserted_visuals:
            parts.append(render_figure_html(vis))
            inserted_visuals.add(vis)

        for sub in sec.subsections:
            parts.append(f'<h3>{html.escape(sub.heading)}</h3>')
            parts.append(blocks_to_html(sub.blocks))

        parts.append("</section>")
        body_sections.append("\n".join(parts))

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>WorldOS Whitepaper — Platform Architecture &amp; Field Direction</title>
  <link rel="stylesheet" href="kit/tokens.css"/>
  <style>
{SHARED_CSS}
    .wp-layout {{
      max-width: var(--wrap-research);
      margin: 0 auto;
      padding: 36px 24px 24px 24px;
      display: grid;
      grid-template-columns: 240px minmax(0, 1fr);
      gap: 44px;
      align-items: start;
    }}
    .wp-toc {{
      position: sticky;
      top: 76px;
      background: var(--paper);
      border: 1px solid var(--line);
      border-radius: var(--radius-research);
      padding: 18px;
    }}
    .wp-toc-title {{
      font-family: var(--font-label);
      font-size: 0.8rem;
      font-weight: 600;
      letter-spacing: 0.12em;
      text-transform: uppercase;
      color: var(--rust);
      margin: 0 0 12px 0;
    }}
    .wp-toc ul {{
      list-style: none;
      margin: 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }}
    .wp-toc a {{
      font-family: var(--font-label);
      font-size: 0.88rem;
      line-height: 1.35;
      color: var(--muted);
      text-decoration: none;
      display: block;
    }}
    .wp-toc a:hover {{ color: var(--rust); }}
    .wp-article {{
      max-width: 72ch;
    }}
    .wp-title-block {{
      padding-bottom: 28px;
      border-bottom: 2px solid var(--espresso);
      margin-bottom: 32px;
    }}
    .wp-title-block h1 {{
      font-family: var(--font-display);
      font-size: clamp(2rem, 3.6vw, 2.85rem);
      line-height: 1.14;
      margin: 0 0 14px 0;
    }}
    .wp-title-block .lead {{
      font-size: 1.15rem;
      color: var(--muted);
      margin: 0;
    }}
    .wp-section {{
      padding: 28px 0;
      border-bottom: 1px solid var(--line);
    }}
    .wp-section h2 {{
      font-family: var(--font-display);
      font-size: clamp(1.45rem, 2.4vw, 1.9rem);
      line-height: 1.22;
      margin: 0 0 14px 0;
    }}
    .wp-section h3 {{
      font-family: var(--font-display);
      font-size: 1.16rem;
      line-height: 1.3;
      margin: 24px 0 8px 0;
      color: var(--ink);
    }}
    .wp-section p {{ margin: 0 0 14px 0; }}
    .wp-section ul, .wp-section ol {{
      margin: 0 0 16px 0;
      padding-left: 22px;
    }}
    .wp-section li {{ margin-bottom: 8px; }}
    @media (max-width: 900px) {{
      .wp-layout {{ grid-template-columns: 1fr; gap: 24px; }}
      .wp-toc {{ position: static; }}
    }}
    @media print {{
      .site-header, .wp-toc {{ display: none !important; }}
      .wp-layout {{ display: block; padding: 0; }}
      .wp-article {{ max-width: none; }}
      body {{ background: var(--paper); }}
    }}
  </style>
</head>
<body>
  <header class="site-header">
    <div class="site-header-inner">
      <a class="brand" href="index.html">World<span>OS</span></a>
      <nav class="nav-links" aria-label="Primary">
        <a href="index.html">Overview</a>
        <a href="whitepaper.html" aria-current="page">Whitepaper</a>
        <a href="deck.html">Keynote Deck</a>
        <button type="button" class="btn btn-ghost" onclick="window.print()">Print / PDF</button>
        <button type="button" class="btn btn-ghost" onclick="toggleTheme()">Theme</button>
      </nav>
    </div>
  </header>

  <div class="wp-layout">
    <aside class="wp-toc" aria-label="Contents">
      <p class="wp-toc-title">Whitepaper Sections</p>
      <ul>
        {toc_items}
      </ul>
    </aside>

    <article class="wp-article">
      <header class="wp-title-block">
        <p class="kicker">PLATFORM ARCHITECTURE &amp; FIELD DIRECTION WHITEPAPER</p>
        <h1>{html.escape(doc.meta.get("title", "WorldOS Platform Architecture"))}</h1>
        <p class="lead">{html.escape(doc.meta.get("subtitle", ""))}</p>
      </header>
      {"".join(body_sections)}
    </article>
  </div>

  <footer class="colophon">
    <span>WorldOS Platform Architecture Whitepaper · Generated from <code>content/worldos-platform-canonical.md</code></span>
    <span><code>review_status: "{html.escape(doc.meta.get("review_status", "draft_awaiting_meaning_review"))}"</code> · <code>claims_allowed: {html.escape(doc.meta.get("claims_allowed", "false"))}</code></span>
  </footer>
  {THEME_SCRIPT}
</body>
</html>
"""


def render_deck_html(doc: CanonicalDoc, slides: list[dict[str, object]]) -> str:
    slide_articles: list[str] = []
    overview_items: list[str] = []

    for idx, sl in enumerate(slides):
        active_cls = " is-active" if idx == 0 else ""
        title_cls = " slide-title" if sl["is_title"] else ""
        vis_html = render_figure_html(str(sl["visual"])) if sl["visual"] else ""
        bullets_html = ""
        if sl["bullets"]:
            lis = "".join(f"<li>{inline_md_to_html(str(b))}</li>" for b in sl["bullets"])  # type: ignore[union-attr]
            bullets_html = f'<ul class="slide-bullets">{lis}</ul>'
        sub_html = f'<p class="slide-subtitle">{inline_md_to_html(str(sl["subtitle"]))}</p>' if sl["subtitle"] else ""

        if sl["is_title"]:
            inner = f"""
              <div class="slide-title-grid">
                <div class="slide-copy">
                  <p class="kicker">{html.escape(str(sl["kicker"]))}</p>
                  <h1>{html.escape(str(sl["heading"]))}</h1>
                  {sub_html}
                </div>
                <div class="slide-visual">{vis_html}</div>
              </div>
            """
        else:
            inner = f"""
              <div class="slide-header-row">
                <p class="kicker">{html.escape(str(sl["kicker"]))}</p>
                <h2>{html.escape(str(sl["heading"]))}</h2>
                {sub_html}
              </div>
              <div class="slide-body-grid">
                <div class="slide-copy">{bullets_html}</div>
                <div class="slide-visual">{vis_html}</div>
              </div>
            """

        slide_articles.append(
            f'<section class="slide{active_cls}{title_cls}" data-index="{idx}" data-notes="{html.escape(str(sl["notes"]))}">'
            f'<div class="slide-card">{inner}</div>'
            f"</section>"
        )
        overview_items.append(
            f'<button type="button" class="ov-card" data-jump="{idx}">'
            f'<span class="ov-kicker">{html.escape(str(sl["kicker"]))}</span>'
            f'<span class="ov-title">{html.escape(str(sl["heading"]))}</span>'
            f"</button>"
        )

    total = len(slides)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>WorldOS Conference Keynote Deck</title>
  <link rel="stylesheet" href="kit/tokens.css"/>
  <style>
{SHARED_CSS}
    body {{
      min-height: 100vh;
      display: flex;
      flex-direction: column;
    }}
    .deck-bar {{
      background: var(--paper);
      border-bottom: 1px solid var(--line);
      padding: 10px 20px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      flex-wrap: wrap;
    }}
    .deck-controls {{
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }}
    .slide-counter {{
      font-family: var(--font-label);
      font-size: 0.9rem;
      font-weight: 600;
      color: var(--muted);
      padding: 0 8px;
      min-width: 58px;
      text-align: center;
    }}
    .deck-stage {{
      flex: 1;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 20px 24px;
    }}
    .slide {{
      display: none;
      width: 100%;
      max-width: 1240px;
    }}
    .slide.is-active {{ display: block; }}
    .slide-card {{
      background: var(--paper);
      border: 1px solid var(--line);
      border-top: 5px solid var(--espresso);
      border-radius: var(--radius-research);
      padding: 34px 38px;
      min-height: 580px;
      display: flex;
      flex-direction: column;
      justify-content: center;
    }}
    .slide-title .slide-card {{
      border-top-color: var(--rust);
    }}
    .slide-title-grid {{
      display: grid;
      grid-template-columns: minmax(0, 1.05fr) minmax(0, 1.15fr);
      gap: 32px;
      align-items: center;
    }}
    .slide-title h1 {{
      font-family: var(--font-display);
      font-size: clamp(1.9rem, 3.1vw, 2.75rem);
      line-height: 1.14;
      margin: 0 0 16px 0;
    }}
    .slide-header-row h2 {{
      font-family: var(--font-display);
      font-size: clamp(1.45rem, 2.3vw, 2rem);
      line-height: 1.18;
      margin: 0 0 10px 0;
    }}
    .slide-subtitle {{
      font-size: 1.03rem;
      color: var(--muted);
      margin: 0 0 18px 0;
      max-width: 72ch;
    }}
    .slide-body-grid {{
      display: grid;
      grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr);
      gap: 28px;
      align-items: center;
      margin-top: 8px;
    }}
    .slide-bullets {{
      margin: 0;
      padding-left: 20px;
      font-size: 0.98rem;
      line-height: 1.52;
    }}
    .slide-bullets li {{
      margin-bottom: 10px;
    }}
    .slide-visual .editorial-figure {{
      margin: 0;
      padding: 12px;
      background: var(--page);
    }}
    .notes-drawer {{
      display: none;
      background: var(--sand);
      border-top: 2px solid var(--espresso);
      padding: 16px 28px;
    }}
    .notes-drawer.is-open {{ display: block; }}
    .notes-drawer-inner {{
      max-width: 1240px;
      margin: 0 auto;
    }}
    .notes-label {{
      font-family: var(--font-label);
      font-size: 0.78rem;
      font-weight: 600;
      letter-spacing: 0.14em;
      text-transform: uppercase;
      color: var(--rust);
      margin: 0 0 6px 0;
    }}
    .notes-text {{
      margin: 0;
      font-size: 0.96rem;
      color: var(--ink);
    }}
    .overview-modal {{
      display: none;
      position: fixed;
      inset: 0;
      z-index: 80;
      background: var(--page);
      padding: 28px;
      overflow-y: auto;
    }}
    .overview-modal.is-open {{ display: block; }}
    .overview-head {{
      max-width: 1200px;
      margin: 0 auto 20px auto;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }}
    .overview-grid {{
      max-width: 1200px;
      margin: 0 auto;
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
      gap: 16px;
    }}
    .ov-card {{
      text-align: left;
      background: var(--paper);
      border: 1px solid var(--line);
      border-top: 3px solid var(--espresso);
      border-radius: var(--radius-research);
      padding: 16px;
      cursor: pointer;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }}
    .ov-card:hover {{ border-top-color: var(--rust); background: var(--sand); }}
    .ov-kicker {{
      font-family: var(--font-label);
      font-size: 0.76rem;
      font-weight: 600;
      letter-spacing: 0.1em;
      color: var(--rust);
    }}
    .ov-title {{
      font-family: var(--font-display);
      font-size: 1rem;
      font-weight: 600;
      line-height: 1.28;
      color: var(--ink);
    }}
    .colophon {{
      margin-top: 0;
      padding: 12px 24px;
      max-width: none;
    }}
    @media (max-width: 960px) {{
      .slide-title-grid, .slide-body-grid {{ grid-template-columns: 1fr; }}
      .slide-card {{ padding: 22px; min-height: auto; }}
    }}
    @media print {{
      .deck-bar, .notes-drawer, .overview-modal, .colophon {{ display: none !important; }}
      .deck-stage {{ display: block; padding: 0; }}
      .slide {{ display: block !important; page-break-after: always; margin-bottom: 24px; }}
      .slide-card {{ min-height: auto; border: 1px solid var(--line); }}
    }}
  </style>
</head>
<body>
  <header class="deck-bar">
    <div class="nav-links">
      <a class="brand" href="index.html">World<span>OS</span></a>
      <a href="index.html">Overview</a>
      <a href="whitepaper.html">Whitepaper</a>
      <a href="deck.html" aria-current="page">Keynote Deck</a>
    </div>
    <div class="deck-controls" role="toolbar" aria-label="Slide controls">
      <button type="button" class="btn btn-ghost" id="btn-prev" title="Previous slide (Left Arrow)">Prev</button>
      <span class="slide-counter" id="slide-counter">1 / {total}</span>
      <button type="button" class="btn btn-ghost" id="btn-next" title="Next slide (Right Arrow)">Next</button>
      <button type="button" class="btn btn-ghost" id="btn-notes" title="Toggle speaker notes (N)">Notes (N)</button>
      <button type="button" class="btn btn-ghost" id="btn-overview" title="Slide index (O)">Index (O)</button>
      <button type="button" class="btn btn-ghost" id="btn-theme" title="Toggle light/dark theme (T)">Theme (T)</button>
      <button type="button" class="btn btn-ghost" onclick="window.print()">Print / PDF</button>
    </div>
  </header>

  <main class="deck-stage" id="deck-stage">
    {"".join(slide_articles)}
  </main>

  <aside class="notes-drawer" id="notes-drawer" aria-label="Speaker notes">
    <div class="notes-drawer-inner">
      <p class="notes-label">Speaker Notes</p>
      <p class="notes-text" id="notes-text"></p>
    </div>
  </aside>

  <div class="overview-modal" id="overview-modal" role="dialog" aria-modal="true" aria-label="Slide index">
    <div class="overview-head">
      <h2 style="font-family:var(--font-display);margin:0;">Keynote Slide Index</h2>
      <button type="button" class="btn btn-ghost" id="btn-close-overview">Close (Esc)</button>
    </div>
    <div class="overview-grid">
      {"".join(overview_items)}
    </div>
  </div>

  <footer class="colophon">
    <span>Keyboard: ArrowLeft / ArrowRight · N Notes · O Index · T Theme</span>
    <span><code>review_status: "{html.escape(doc.meta.get("review_status", "draft_awaiting_meaning_review"))}"</code> · <code>claims_allowed: {html.escape(doc.meta.get("claims_allowed", "false"))}</code></span>
  </footer>

  {THEME_SCRIPT}
  <script>
  (function() {{
    var slides = Array.prototype.slice.call(document.querySelectorAll('.slide'));
    var counter = document.getElementById('slide-counter');
    var notesDrawer = document.getElementById('notes-drawer');
    var notesText = document.getElementById('notes-text');
    var overviewModal = document.getElementById('overview-modal');
    var idx = 0;

    function show(n) {{
      idx = Math.max(0, Math.min(slides.length - 1, n));
      slides.forEach(function(el, i) {{
        el.classList.toggle('is-active', i === idx);
      }});
      counter.textContent = (idx + 1) + ' / ' + slides.length;
      notesText.textContent = slides[idx].getAttribute('data-notes') || '';
    }}

    document.getElementById('btn-prev').addEventListener('click', function() {{ show(idx - 1); }});
    document.getElementById('btn-next').addEventListener('click', function() {{ show(idx + 1); }});
    document.getElementById('btn-notes').addEventListener('click', function() {{ notesDrawer.classList.toggle('is-open'); }});
    document.getElementById('btn-overview').addEventListener('click', function() {{ overviewModal.classList.toggle('is-open'); }});
    document.getElementById('btn-close-overview').addEventListener('click', function() {{ overviewModal.classList.remove('is-open'); }});
    document.getElementById('btn-theme').addEventListener('click', function() {{ window.toggleTheme(); }});

    document.querySelectorAll('.ov-card').forEach(function(btn) {{
      btn.addEventListener('click', function() {{
        var target = parseInt(btn.getAttribute('data-jump') || '0', 10);
        overviewModal.classList.remove('is-open');
        show(target);
      }});
    }});

    document.addEventListener('keydown', function(e) {{
      if (e.target && (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA')) return;
      if (e.key === 'ArrowRight' || e.key === 'PageDown') {{ e.preventDefault(); show(idx + 1); }}
      else if (e.key === 'ArrowLeft' || e.key === 'PageUp') {{ e.preventDefault(); show(idx - 1); }}
      else if (e.key === 'Home') {{ e.preventDefault(); show(0); }}
      else if (e.key === 'End') {{ e.preventDefault(); show(slides.length - 1); }}
      else if (e.key === 'n' || e.key === 'N') {{ notesDrawer.classList.toggle('is-open'); }}
      else if (e.key === 'o' || e.key === 'O') {{ overviewModal.classList.toggle('is-open'); }}
      else if (e.key === 't' || e.key === 'T') {{ window.toggleTheme(); }}
      else if (e.key === 'Escape') {{ overviewModal.classList.remove('is-open'); notesDrawer.classList.remove('is-open'); }}
    }});

    show(0);
  }})();
  </script>
</body>
</html>
"""


def main() -> None:
    doc = parse_canonical(CANONICAL_PATH)
    slides = build_slides_data(doc)

    for out_path in (
        OUT_WHITEPAPER_MD,
        OUT_DECK_MD,
        OUT_INDEX_HTML,
        OUT_WHITEPAPER_HTML,
        OUT_DECK_HTML,
    ):
        out_path.parent.mkdir(parents=True, exist_ok=True)

    OUT_WHITEPAPER_MD.write_text(render_whitepaper_md(doc), encoding="utf-8")
    OUT_DECK_MD.write_text(render_deck_md(doc, slides), encoding="utf-8")
    OUT_INDEX_HTML.write_text(render_index_html(doc), encoding="utf-8")
    OUT_WHITEPAPER_HTML.write_text(render_whitepaper_html(doc), encoding="utf-8")
    OUT_DECK_HTML.write_text(render_deck_html(doc, slides), encoding="utf-8")

    print(f"Rendered 5 synchronized outputs from {CANONICAL_PATH.relative_to(ROOT)} ({len(slides)} slides).")


if __name__ == "__main__":
    main()

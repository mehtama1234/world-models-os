# House kit (copied)

Core files of the house design kit, version in `VERSION`, copied unchanged from the kit's source repository.
Do not edit them here; copy a newer kit over them instead. MIT licence in `LICENSE`; the serif font's OFL licence is in `fonts/`.

- `fonts.css`, `fonts/`: Source Serif 4, served from this repo (no font CDN).
- `tokens.css`: colour (light and dark, by the reader's system setting), type scale, spacing, motion.
- `components.css`, `premium.css`: the `hk-` pieces (pills, figure plates, panels and so on).
- `drawkit/`: the isometric drawing library and its styles. `scripts/draw_figures.py` uses it at build time
  to write `src/components/figures.generated.ts`; the pages ship only the SVG.

Evidence labels used on figures: Measured, Simulated, Planning estimate, Assumed, Not known, and Illustrative
for drawings that carry no numbers.

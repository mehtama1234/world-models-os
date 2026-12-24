import { HK_DEFS } from "./figures.generated";

/** A drawkit figure written by scripts/draw_figures.py. The SVG is static, made at build time. */
export function HouseFigure({ html, className }: { html: string; className?: string }) {
  return <div className={className} dangerouslySetInnerHTML={{ __html: HK_DEFS + html }} />;
}

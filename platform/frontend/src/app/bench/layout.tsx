import "./bench.css";
import { Chrome } from "./ui";

export const metadata = {
  title: "WorldOS · release bench",
  description:
    "A scale model of WorldOS: freeze a forecast, pick the next physical trial, record the outcome and decide HOLD or RELEASE from finite bounds. Every number links to its source line.",
};

export default function BenchLayout({ children }: { children: React.ReactNode }) {
  return <Chrome>{children}</Chrome>;
}

import "./style.css";
import { Shell } from "@/components/Shell";
export const metadata = {
  title: "WorldOS · Research cockpit",
  description:
    "Counterfactual simulation, runtime telemetry and executable verification.",
};
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <Shell>{children}</Shell>
      </body>
    </html>
  );
}

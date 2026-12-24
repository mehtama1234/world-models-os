// House kit (copied core files, see src/house-kit/README.md): fonts, tokens, pieces, drawings. Then the cockpit's own sheet.
import "../house-kit/fonts.css";
import "../house-kit/tokens.css";
import "../house-kit/components.css";
import "../house-kit/premium.css";
import "../house-kit/drawkit/drawkit.css";
import "./style.css";
import { Shell } from "@/components/Shell";
export const metadata = {
  title: "WorldOS · World model operating platform",
  description:
    "Operate world models with simulation, runtime controls, federated workers, and evidence review.",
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

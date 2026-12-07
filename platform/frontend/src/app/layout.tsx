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

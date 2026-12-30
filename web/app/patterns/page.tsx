import type { Metadata } from "next";
import { PatternLibrary } from "../../components/PatternLibrary";
import "../../components/extended/extended.css";
import "../../components/patterns.css";

export const metadata: Metadata = {
  title: "Network Pattern Library · FreezeFrame",
  description:
    "Illustrative reference library of known money-mule transaction-network patterns, indicators, legitimate explanations, and investigation considerations.",
};

export default function PatternsPage() {
  return <PatternLibrary />;
}

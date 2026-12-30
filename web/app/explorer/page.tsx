import { readFile } from "node:fs/promises";
import path from "node:path";
import { Workspace } from "../../components/Workspace";
import "./workspace.css";
import "../../components/extended/extended.css";

export const metadata = {
  title: "Investigation workspace · FreezeFrame",
  description: "Trace transfers at a selected time, review evidence and compare fictional holds.",
};

export default async function ExplorerPage() {
  const fixture = (name: string) => readFile(path.join(process.cwd(), "../contracts", name), "utf8");
  const [relay, merchant] = await Promise.all([fixture("transfers.csv"), fixture("merchant.csv")]);
  return <Workspace relay={relay} merchant={merchant} />;
}

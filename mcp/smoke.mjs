// Smoke test: spawn server.mjs over stdio and call the read-only tools.
// Safe by design: no rerun, no publish, no paid window view; create_apartment only with dry_run=true.
import path from "node:path";
import fs from "node:fs";
import os from "node:os";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
// Apartment to inspect: first argument, else $SMOKE_APT, else the sample loft.
const APT = process.argv[2] || process.env.SMOKE_APT || "loft";
const ADDRESS = process.env.SMOKE_ADDRESS || "Plac Defilad 1, Warszawa";

const transport = new StdioClientTransport({ command: process.execPath, args: [path.join(__dirname, "server.mjs")], env: { ...process.env }, stderr: "inherit" });
const client = new Client({ name: "archviz-smoke", version: "0.1.0" });
await client.connect(transport);

const show = (label, r) => {
  const text = r.content?.[0]?.text ?? "";
  console.log(`\n=== ${label}${r.isError ? " (isError)" : ""} ===\n${text.split("\n").slice(0, 18).join("\n")}`);
  if (r.structuredContent) console.log(`[structured keys: ${Object.keys(r.structuredContent).join(", ")}]`);
};

const { tools } = await client.listTools();
console.log(`tools (${tools.length}): ${tools.map((t) => t.name).join(", ")}`);

show("list_apartments", await client.callTool({ name: "list_apartments", arguments: {} }));
show(`get_apartment ${APT}`, await client.callTool({ name: "get_apartment", arguments: { id: APT } }));
show(`get_qa_report ${APT} (high only)`, await client.callTool({ name: "get_qa_report", arguments: { id: APT, min_severity: "high", limit: 6 } }));
show("get_apartment unknown id", await client.callTool({ name: "get_apartment", arguments: { id: "nope123" } }));

// Validation paths: never reach the API.
show("create_apartment missing plan", await client.callTool({ name: "create_apartment", arguments: { title: "Test", address: ADDRESS, floor: 3, windows_facing: "E", plan_path: "~/Downloads/does-not-exist.pdf", dry_run: true } }));
const tmpTxt = path.join(os.tmpdir(), "archviz-smoke-plan.txt");
fs.writeFileSync(tmpTxt, "x");
show("create_apartment bad extension", await client.callTool({ name: "create_apartment", arguments: { title: "Test", address: ADDRESS, floor: 3, plan_path: tmpTxt, dry_run: true } }));
fs.unlinkSync(tmpTxt);

// Only with an explicit flag: dry-run intake against the API (creates an apartment folder if the endpoint exists).
// The plan comes from $SMOKE_PLAN, else data/apartments/<APT>/floorplan.pdf (not shipped with the samples).
if (process.env.SMOKE_CREATE_DRY === "1") {
  const plan = process.env.SMOKE_PLAN ? path.resolve(process.env.SMOKE_PLAN.replace(/^~(?=\/)/, os.homedir())) : path.resolve(__dirname, "../data/apartments", APT, "floorplan.pdf");
  if (!fs.existsSync(plan)) {
    console.log(`\n=== create_apartment dry_run (skipped) ===\nNo plan file at ${plan}. Set SMOKE_PLAN=/path/to/plan.pdf (or .dxf, .png) to run this step.`);
  } else show("create_apartment dry_run", await client.callTool({ name: "create_apartment", arguments: { title: "MCP smoke", address: ADDRESS, floor: 3, windows_facing: "E", style: "warm minimalism", plan_path: plan, dry_run: true } }));
}

await client.close();

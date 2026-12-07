#!/usr/bin/env node
// ArchViz MCP server: lets a developer drive the apartment engine (intake -> pipeline -> QA -> live walk)
// from their own Claude (Desktop / Code) over stdio. It only wraps the local HTTP API in web/server/proxy.mjs.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const API = (process.env.ARCHVIZ_API || "http://localhost:4000").replace(/\/+$/, "");
const PUBLIC_URL = process.env.ARCHVIZ_PUBLIC_URL || "http://localhost:5173/";
const REPO_ROOT = process.env.ARCHVIZ_ROOT || path.resolve(__dirname, "..");
const API_IS_LOCAL = (() => {
  try {
    return ["localhost", "127.0.0.1", "::1", "[::1]"].includes(new URL(API).hostname);
  } catch {
    return false;
  }
})();

const PLAN_EXT = new Set([".pdf", ".dwg", ".dxf", ".png", ".jpg", ".jpeg"]);
const PHOTO_EXT = new Set([".png", ".jpg", ".jpeg", ".webp"]);
const MAX_UPLOAD_MB = 40;
const SEVERITY_ORDER = { high: 0, medium: 1, low: 2 };
const FINAL_STATUSES = new Set(["completed", "failed", "cancelled", "error"]);

// ---------------------------------------------------------------------------
// HTTP + result helpers
// ---------------------------------------------------------------------------

class UserError extends Error {}

async function api(method, route, body, { timeoutMs = 15000, notFound } = {}) {
  let res;
  try {
    res = await fetch(API + route, {
      method,
      headers: body ? { "content-type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (e) {
    if (e?.name === "TimeoutError") throw new UserError(`API at ${API} did not answer ${method} ${route} within ${Math.round(timeoutMs / 1000)} s. Check that the server in web/ is healthy and retry.`);
    throw new UserError(`API not reachable at ${API}. Start it with \`pnpm dev\` in web/ (or ./start_demo.sh), or set ARCHVIZ_API.`);
  }
  const text = await res.text();
  let json = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    /* non-JSON */
  }
  if (res.status === 404 && notFound) throw new UserError(notFound);
  // The proxy answers unknown routes with {"error":"Not found"}; anything more specific is a real 404 from a handler.
  if (res.status === 404 && (!json?.error || /^not found$/i.test(json.error))) {
    throw new UserError(`Endpoint ${method} ${route} does not exist on the API at ${API} (404). Update web/server/proxy.mjs and restart \`pnpm dev\` in web/.`);
  }
  if (!res.ok || json?.ok === false) {
    const cause = json?.error || json?.message || text.slice(0, 200) || res.statusText;
    const err = new UserError(`API ${method} ${route} failed (${res.status}): ${String(cause).split("\n")[0]}`);
    err.status = res.status;
    err.json = json;
    throw err;
  }
  if (json === null) throw new UserError(`API ${method} ${route} returned non-JSON (${res.status}). Is ARCHVIZ_API pointing at the API port (4000), not the web port?`);
  return json;
}

function ok(text, structured) {
  const content = [{ type: "text", text }];
  if (structured) content.push({ type: "text", text: JSON.stringify(structured) });
  return { content, ...(structured ? { structuredContent: structured } : {}) };
}

function fail(message) {
  return { isError: true, content: [{ type: "text", text: message }] };
}

// Never leak stack traces: known problems become one-line causes, the rest a generic line.
function safe(fn) {
  return async (args, extra) => {
    try {
      return await fn(args, extra);
    } catch (e) {
      if (e instanceof UserError) return fail(e.message);
      const msg = String(e?.message || e).split("\n")[0];
      process.stderr.write(`[archviz-mcp] ${e?.stack || e}\n`);
      return fail(`Unexpected error: ${msg}. Check the API logs in web/ and retry.`);
    }
  };
}

const abs = (u) => (!u ? u : /^https?:\/\//.test(u) ? u : API + (u.startsWith("/") ? u : "/" + u));
const fmtDur = (s) => (s === null || s === undefined ? "" : s >= 60 ? `${Math.floor(s / 60)} min ${Math.round(s % 60)} s` : `${Number(s).toFixed(1)} s`);
const expandPath = (p) => path.resolve(String(p).replace(/^~(?=$|\/)/, os.homedir()));

function stageProgress(stages = []) {
  const finished = stages.filter((s) => ["done", "skipped", "failed"].includes(s.status)).length;
  const current = stages.find((s) => s.status === "running") || stages.find((s) => s.status === "failed");
  return { finished, total: stages.length, current: current ? `${current.id} ${current.status}` : null };
}

function stageLines(stages = []) {
  return stages.map((s, i) => `${i + 1}. ${s.label || s.id} [${s.id}]: ${s.status}${s.duration_s ? ` (${fmtDur(s.duration_s)})` : ""}${s.summary ? ` | ${s.summary}` : ""}`);
}

function sortFindings(findings = []) {
  return [...findings].sort((a, b) => (SEVERITY_ORDER[a.severity] ?? 9) - (SEVERITY_ORDER[b.severity] ?? 9));
}

function findingLine(f) {
  const xy = Array.isArray(f.plan_xy_m) ? ` @ plan (${f.plan_xy_m.map((v) => Number(v).toFixed(2)).join(", ")}) m` : "";
  return `[${f.severity}] ${f.kind}: ${(f.items || []).join(" + ")}${xy}${f.fix_hint ? ` -> ${f.fix_hint}` : ""}`;
}

function slimFinding(f) {
  return { kind: f.kind, severity: f.severity, items: f.items, plan_xy_m: f.plan_xy_m, fix_hint: f.fix_hint };
}

async function getDashboard() {
  const d = await api("GET", "/api/dashboard");
  return { higgsfield: d.higgsfield || null, apartments: Array.isArray(d.apartments) ? d.apartments : [] };
}

async function getStatus(id) {
  return api("GET", `/api/workflow/status${id ? `?apt=${encodeURIComponent(id)}` : ""}`);
}

function unknownApt(id, apartments) {
  return new UserError(`Unknown apartment id '${id}'. Known ids: ${apartments.map((a) => a.id).join(", ") || "(none)"}. Use list_apartments.`);
}

// The dashboard caps QA findings at 60; when the API runs on this machine read the full report file (read-only).
function fullQaFindings(id, qa) {
  if (!qa || !API_IS_LOCAL || (qa.findings || []).length >= (qa.total || 0)) return qa?.findings || [];
  try {
    const p = path.join(REPO_ROOT, "data/apartments", id, "ue_meta/qa_review.json");
    const full = JSON.parse(fs.readFileSync(p, "utf-8"));
    return Array.isArray(full.findings) ? full.findings : qa.findings || [];
  } catch {
    return qa.findings || [];
  }
}

function embedSnippet(url, title) {
  return `<iframe src="${url}" title="${String(title || "Apartment walkthrough").replace(/"/g, "&quot;")}" width="100%" height="600" style="border:0;border-radius:12px" allow="fullscreen; autoplay" allowfullscreen loading="lazy"></iframe>`;
}

// ---------------------------------------------------------------------------
// Server + tools
// ---------------------------------------------------------------------------

const server = new McpServer(
  { name: "archviz", version: "0.1.0" },
  {
    instructions:
      "Drives the ArchViz apartment engine: floor plan -> furnished, photoreal Unreal Engine walk streamed to the browser. " +
      "Typical flow: create_apartment -> wait_for_pipeline -> get_qa_report -> (rerun_pipeline after fixes) -> publish_walk. " +
      "Only one pipeline runs at a time and only one apartment is live on the walk stream at a time. " +
      "generate_window_view costs money; publish_walk and rerun_pipeline (with deploy) interrupt the live stream; confirm with the user first.",
  },
);

server.registerTool(
  "list_apartments",
  {
    title: "List apartments",
    description: "List all apartments in the engine (the 'Apartments' panel): id, title, whether it is the live walk, pipeline status, QA counts (total / high). Also shows a pipeline that is running right now.",
    inputSchema: {},
  },
  safe(async () => {
    const [{ higgsfield, apartments }, status] = await Promise.all([getDashboard(), getStatus().catch(() => null)]);
    const rows = apartments.map((a) => {
      const p = stageProgress(a.run?.stages);
      return {
        id: a.id,
        title: a.title,
        subtitle: a.subtitle,
        live: Boolean(a.live),
        pipeline: status?.running && status.activeApt === a.id ? "running" : a.run?.status || "no run",
        stages: `${p.finished}/${p.total}`,
        qa: a.qa ? { total: a.qa.total, high: a.qa.high } : null,
      };
    });
    // A brand-new apartment shows up in the dashboard only after its Unreal build; surface the running one anyway.
    if (status?.running && status.activeApt && !rows.some((r) => r.id === status.activeApt)) {
      const p = stageProgress(status.run?.stages);
      rows.push({ id: status.activeApt, title: status.activeApt, subtitle: "in pipeline (not built yet)", live: false, pipeline: "running", stages: `${p.finished}/${p.total}`, qa: null });
    }
    const lines = rows.map((r) => `- ${r.id}: ${r.title}${r.subtitle ? ` (${r.subtitle})` : ""}${r.live ? " [LIVE]" : ""} | pipeline ${r.pipeline} ${r.stages} | QA ${r.qa ? `${r.qa.total} findings, ${r.qa.high} high` : "n/a"}`);
    const credits = higgsfield ? `\nHiggsfield credits left: ${higgsfield.remaining} (${higgsfield.plan})` : "";
    return ok(`${rows.length} apartments:\n${lines.join("\n")}${credits}`, { apartments: rows, higgsfield: higgsfield ? { remaining: higgsfield.remaining, plan: higgsfield.plan } : null });
  }),
);

server.registerTool(
  "get_apartment",
  {
    title: "Get apartment status",
    description: "Full status of one apartment: pipeline stages in order (status, duration, summary), QA findings (high/medium first), window views, gallery stills and the live walk URL.",
    inputSchema: { id: z.string().min(1).describe("Apartment id slug, e.g. loft") },
  },
  safe(async ({ id }) => {
    const [{ apartments }, status] = await Promise.all([getDashboard(), getStatus(id).catch(() => null)]);
    const a = apartments.find((x) => x.id === id);
    const running = Boolean(status?.running && status.activeApt === id);
    if (!a) {
      const run = status?.run && status.run.apt_id === id ? status.run : null;
      if (!run) throw unknownApt(id, apartments);
      const out = { id, built: false, running, run: { status: running ? "running" : run.status, started_at: run.started_at, stages: run.stages || [] } };
      return ok(`${id}: not built in Unreal yet (it appears in the panel after the build stage). Pipeline ${out.run.status}.\n${stageLines(run.stages).join("\n")}${run.error ? `\nError: ${run.error}` : ""}`, out);
    }
    const findings = sortFindings(fullQaFindings(id, a.qa));
    const out = {
      id: a.id,
      title: a.title,
      subtitle: a.subtitle,
      areaM2: a.areaM2,
      rooms: a.rooms,
      live: Boolean(a.live),
      liveUrl: a.live ? PUBLIC_URL : null,
      run: a.run ? { status: running ? "running" : a.run.status, started_at: a.run.started_at, finished_at: a.run.finished_at, credits_used: a.run.credits_used, stages: a.run.stages } : null,
      qa: a.qa ? { generated_at: a.qa.generated_at, total: a.qa.total, high: a.qa.high, counts: a.qa.counts, top: findings.slice(0, 15).map(slimFinding) } : null,
      windowViews: (a.windowViews || []).map((w) => ({ file: w.file, url: abs(w.url) })),
      windowViewMeta: a.windowViewMeta ? { building: a.windowViewMeta.building_name, floor: a.windowViewMeta.floor, azimuth_deg: a.windowViewMeta.azimuth_deg, direction: a.windowViewMeta.direction, landmarks: (a.windowViewMeta.visible_landmarks || []).map((l) => l.name) } : null,
      gallery: (a.gallery || []).map((g) => ({ label: g.label, url: abs(g.url) })),
    };
    const t = [
      `${a.title} [${a.id}] ${a.subtitle || ""}`.trim(),
      `${a.areaM2} m², ${a.rooms} rooms. ${a.live ? `LIVE at ${PUBLIC_URL}` : "Not live (publish_walk makes it live)."}`,
      out.run ? `Pipeline: ${out.run.status}${out.run.finished_at ? `, finished ${out.run.finished_at}` : ""}` : "Pipeline: no run recorded",
      ...stageLines(out.run?.stages),
      a.qa ? `QA: ${a.qa.total} findings (${a.qa.counts?.by_severity ? Object.entries(a.qa.counts.by_severity).map(([k, v]) => `${v} ${k}`).join(", ") : `${a.qa.high} high`}). Top:` : "QA: no report yet",
      ...findings.slice(0, 5).map((f) => "  " + findingLine(f)),
      out.windowViewMeta ? `Window view: ${out.windowViewMeta.building}, floor ${out.windowViewMeta.floor}, facing ${out.windowViewMeta.direction} (${out.windowViewMeta.azimuth_deg}°); sees ${out.windowViewMeta.landmarks.slice(0, 4).join(", ")}` : null,
      out.windowViews.length ? `Window panoramas: ${out.windowViews.map((w) => w.url).join(" ")}` : null,
    ].filter(Boolean);
    return ok(t.join("\n"), out);
  }),
);

server.registerTool(
  "create_apartment",
  {
    title: "Create apartment (intake)",
    description:
      "Intake of a new apartment: creates it from a floor plan file (PDF, DWG, DXF, PNG or JPG) and starts the pipeline: plan parse -> furniture staging -> window view from the real address -> 3D scene -> Unreal build -> QA -> publish. " +
      "Give windows_facing (compass direction of the main windows) or an exact azimuth in degrees. Use dry_run=true to only run the cheap local stages (parse, staging, window view) without the GPU build. Returns the new id; then call wait_for_pipeline.",
    inputSchema: {
      title: z.string().min(1).describe("Display name, e.g. 'Riverside / unit 12'"),
      address: z.string().min(3).describe("Street address in Warsaw, used for geocoding and the window view"),
      floor: z.number().int().min(-2).max(100).describe("Floor number, 0 = ground floor"),
      windows_facing: z.enum(["N", "NE", "E", "SE", "S", "SW", "W", "NW"]).optional().describe("Main window direction (N/E/S/W...)"),
      azimuth: z.number().min(0).max(360).optional().describe("Exact window azimuth in degrees (0 = north, 90 = east); overrides windows_facing"),
      style: z.string().optional().describe("Interior style in plain words (English or Polish), e.g. 'warm minimalism, oak, linen'"),
      plan_path: z.string().min(1).describe("Absolute or ~ path to the floor plan file on this machine (PDF/DWG/DXF/PNG/JPG)"),
      photo_paths: z.array(z.string()).optional().describe("Optional reference photos (mood, finishes) as local paths"),
      dry_run: z.boolean().default(false).describe("true = validate + run only stages 1-3 locally, no GPU build, no cost"),
    },
  },
  safe(async (args) => {
    const planPath = expandPath(args.plan_path);
    if (!fs.existsSync(planPath) || !fs.statSync(planPath).isFile()) throw new UserError(`Floor plan not found: ${planPath}. Give the full path to a PDF/DWG/DXF/PNG/JPG file.`);
    const ext = path.extname(planPath).toLowerCase();
    if (!PLAN_EXT.has(ext)) throw new UserError(`Unsupported floor plan type '${ext || "none"}'. Use PDF, DWG, DXF, PNG or JPG.`);
    const photoPaths = (args.photo_paths || []).map(expandPath);
    for (const p of photoPaths) {
      if (!fs.existsSync(p) || !fs.statSync(p).isFile()) throw new UserError(`Reference photo not found: ${p}`);
      if (!PHOTO_EXT.has(path.extname(p).toLowerCase())) throw new UserError(`Unsupported photo type: ${path.basename(p)}. Use JPG, PNG or WEBP.`);
    }
    for (const p of [planPath, ...photoPaths]) {
      const mb = fs.statSync(p).size / 1048576;
      if (mb > MAX_UPLOAD_MB) throw new UserError(`${path.basename(p)} is ${mb.toFixed(0)} MB; the limit is ${MAX_UPLOAD_MB} MB. Export a smaller file.`);
    }

    const body = {
      title: args.title,
      address: args.address,
      floor: args.floor,
      ...(args.windows_facing ? { windowsFacing: args.windows_facing } : {}),
      ...(args.azimuth !== undefined ? { azimuth: args.azimuth } : {}),
      ...(args.style ? { style: args.style } : {}),
      dryRun: Boolean(args.dry_run),
    };
    // Same machine: send paths. Remote API: send file contents.
    if (API_IS_LOCAL) {
      body.planPath = planPath;
      if (photoPaths.length) body.photoPaths = photoPaths;
    } else {
      body.plan = { filename: path.basename(planPath), base64: fs.readFileSync(planPath).toString("base64") };
      if (photoPaths.length) body.photos = photoPaths.map((p) => ({ filename: path.basename(p), base64: fs.readFileSync(p).toString("base64") }));
    }

    let out;
    try {
      out = await api("POST", "/api/apartments", body, {
        timeoutMs: 120000,
        notFound: `Creating apartments is not available on this API yet (POST /api/apartments returned 404). Restart \`pnpm dev\` in web/ once the endpoint lands, or use the Workflow Studio in the web panel. Plan file checked OK: ${planPath}`,
      });
    } catch (e) {
      if (e.status === 409) throw new UserError(`Another pipeline is running (${e.json?.error || "busy"}). Wait for it with wait_for_pipeline, then retry.`);
      throw e;
    }
    const id = out.id || out.run?.apt || out.apt;
    // The API creates the folder even when the pipeline slot is busy; it then returns ok:true with run.ok=false.
    if (out.run && out.run.ok === false) {
      return ok(`Apartment '${id}' was created, but the pipeline did NOT start: ${out.run.error || "another pipeline is running"}. When that run finishes, start this one with rerun_pipeline {"id":"${id}"}.`, { id, dryRun: Boolean(args.dry_run), started: false, run: out.run, apartment: out.apartment ?? null });
    }
    const next = args.dry_run
      ? `Dry run started for '${id}' (parse, staging, window view only; no GPU build). Next: wait_for_pipeline {"id":"${id}"}.`
      : `Apartment '${id}' created, pipeline started (takes a few minutes; the 3D scene and Unreal build run on the GPU PC). Next: wait_for_pipeline {"id":"${id}"}, then get_qa_report, then publish_walk.`;
    return ok(next, { id, dryRun: Boolean(args.dry_run), run: out.run ?? null, sent: { planPath: API_IS_LOCAL ? planPath : undefined, photos: photoPaths.length } });
  }),
);

server.registerTool(
  "wait_for_pipeline",
  {
    title: "Wait for pipeline",
    description: "Wait until an apartment's pipeline finishes (polls every ~5 s), reporting stage-by-stage progress (etapy). Default timeout 20 min, max 60. If it times out, call again; nothing is cancelled. Sends MCP progress notifications when the client asks for them.",
    inputSchema: {
      id: z.string().min(1).describe("Apartment id slug"),
      timeout_min: z.number().min(0.1).max(60).default(20).describe("Give up waiting after this many minutes (max 60)"),
      poll_s: z.number().min(2).max(60).default(5).describe("Polling interval in seconds"),
    },
  },
  safe(async ({ id, timeout_min, poll_s }, extra) => {
    const token = extra?._meta?.progressToken;
    const deadline = Date.now() + timeout_min * 60000;
    const t0 = Date.now();
    let last = null;
    let lastKey = "";
    let misses = 0;
    let tick = 0;
    for (;;) {
      if (extra?.signal?.aborted) throw new UserError(`Stopped waiting for '${id}' (request cancelled). The pipeline keeps running.`);
      let st;
      try {
        st = await getStatus(id);
        misses = 0;
      } catch (e) {
        if (++misses >= 3) throw e;
        st = null;
      }
      if (st) {
        const run = st.run && (!st.run.apt_id || st.run.apt_id === id) ? st.run : null;
        const running = Boolean(st.running && st.activeApt === id);
        if (!run && !running) throw new UserError(`No pipeline run found for '${id}'. Start one with create_apartment or rerun_pipeline.`);
        last = { running, run };
        const p = stageProgress(run?.stages);
        const key = `${running}|${(run?.stages || []).map((s) => s.status).join(",")}`;
        if (token !== undefined && (key !== lastKey || tick % 6 === 0)) {
          // Heartbeat every ~30 s also keeps clients with progress-reset timeouts alive.
          await extra.sendNotification({ method: "notifications/progress", params: { progressToken: token, progress: p.finished, total: p.total || 1, message: `${id}: ${p.current || (running ? "starting" : run?.status)} (${p.finished}/${p.total})` } }).catch(() => {});
        }
        lastKey = key;
        if (!running && run && (FINAL_STATUSES.has(run.status) || run.status !== "running")) break;
      }
      if (Date.now() + poll_s * 1000 > deadline) {
        const p = stageProgress(last?.run?.stages);
        return ok(`Still running after ${fmtDur((Date.now() - t0) / 1000)}: ${p.current || "starting"} (${p.finished}/${p.total} stages finished). Call wait_for_pipeline again to keep waiting.\n${stageLines(last?.run?.stages).join("\n")}`, { id, finished: false, status: "running", stages: last?.run?.stages || [] });
      }
      tick++;
      await new Promise((r) => setTimeout(r, poll_s * 1000));
    }
    const run = last.run;
    const failed = run.status !== "completed";
    const failedStage = (run.stages || []).find((s) => s.status === "failed");
    const head = failed
      ? `Pipeline for '${id}' ${run.status}${failedStage ? ` at stage ${failedStage.id}` : ""}${run.error ? `: ${String(run.error).split("\n")[0]}` : ""}. Fix the cause, then rerun_pipeline.`
      : `Pipeline for '${id}' completed in ${fmtDur((Date.parse(run.finished_at) - Date.parse(run.started_at)) / 1000) || "?"}. Next: get_qa_report, then publish_walk.`;
    return ok(`${head}\n${stageLines(run.stages).join("\n")}`, { id, finished: true, status: run.status, started_at: run.started_at, finished_at: run.finished_at, error: run.error ?? null, stages: run.stages || [] });
  }),
);

server.registerTool(
  "rerun_pipeline",
  {
    title: "Re-run pipeline",
    description:
      "Re-run the pipeline for an existing apartment with its last settings (style, building, floor, window azimuth, plan file). Use after fixing QA findings or changing the plan. " +
      "restage=true redoes furniture staging. By default it does NOT restart the live stream (no_deploy=true); use publish_walk afterwards. Fails if another pipeline is running. Confirm with the user before running: it occupies the GPU PC for a few minutes.",
    inputSchema: {
      id: z.string().min(1).describe("Apartment id slug"),
      restage: z.boolean().default(false).describe("Redo automatic furniture staging"),
      no_deploy: z.boolean().default(true).describe("true = build only, do not restart the live walk stream"),
      dry_run: z.boolean().default(false).describe("true = only cheap local stages 1-3, no GPU build"),
    },
  },
  safe(async ({ id, restage, no_deploy, dry_run }) => {
    // The run endpoint falls back to the sample tower / floor 7 / 350° when these are missing, so always send the apartment's own settings.
    const [status, list] = await Promise.all([getStatus(id), api("GET", "/api/apartments").catch(() => null)]);
    const meta = status?.run && status.run.apt_id === id ? status.run.meta || {} : {};
    const entry = (list?.apartments || []).find((a) => a.id === id) || {};
    if (!Object.keys(meta).length && !entry.id) throw new UserError(`Unknown apartment id '${id}' (no previous run and not in the apartment list). Use list_apartments or create_apartment.`);
    const body = {
      apt: id,
      mood: meta.mood || entry.mood,
      building: meta.building || entry.building,
      floor: meta.floor ?? entry.floor,
      azimuth: meta.azimuth ?? entry.azimuth,
      ...(meta.max_credits !== undefined ? { maxCredits: meta.max_credits } : {}),
      ...(meta.input ? { inputPath: meta.input } : {}),
      ...(meta.address ? { address: meta.address } : {}),
      restage,
      noDeploy: no_deploy,
      dryRun: dry_run,
    };
    let out;
    try {
      out = await api("POST", "/api/workflow/run", body);
    } catch (e) {
      if (e.status === 409) throw new UserError(`Another pipeline is running (${e.json?.error || "busy"}). Wait with wait_for_pipeline for that apartment, then retry.`);
      throw e;
    }
    return ok(`Pipeline re-run started for '${id}' (${dry_run ? "dry run, stages 1-3" : no_deploy ? "build only, live stream untouched" : "build + live deploy"}${restage ? ", restaging furniture" : ""}). Next: wait_for_pipeline {"id":"${id}"}.`, { id, started: true, settings: body, api: out });
  }),
);

server.registerTool(
  "generate_window_view",
  {
    title: "Generate window view (paid)",
    description: "COSTS MONEY (~$0.30 per call, paid image model): regenerates the address-specific window panoramas (day / night) for an apartment. Ask the user for confirmation before calling. Optionally pass a corrected address.",
    inputSchema: {
      id: z.string().min(1).describe("Apartment id slug"),
      address: z.string().optional().describe("Corrected street address, if the current one is wrong"),
    },
  },
  safe(async ({ id, address }) => {
    const out = await api("POST", "/api/window-view/generate", { apt: id, ...(address ? { address } : {}) }, {
      timeoutMs: 300000,
      notFound: "Window view generation is not available on this API yet (POST /api/window-view/generate returned 404). Restart `pnpm dev` in web/ once the endpoint lands.",
    });
    // The API answers 202 and generates in the background (~1 min).
    return ok(`Window view generation started for '${id}'${address ? ` (address: ${address})` : ""}: ~1 min, ~$0.30. Then check get_apartment for the new panoramas and rerun_pipeline so they reach the walk.${out.note ? `\nAPI: ${out.note}` : ""}`, { id, started: true, api: out });
  }),
);

server.registerTool(
  "publish_walk",
  {
    title: "Publish walk (go live)",
    description: "Make this apartment the live walk stream and return the walk URL plus an <iframe> embed snippet for the developer's apartment page. There is ONE live stream: switching replaces whatever apartment is live now for every viewer. Confirm with the user first.",
    inputSchema: { id: z.string().min(1).describe("Apartment id slug (must be built in Unreal)") },
  },
  safe(async ({ id }) => {
    const out = await api("POST", "/api/apartments/switch", { aptId: id }, { timeoutMs: 90000 });
    const url = PUBLIC_URL;
    return ok(`'${id}' is now live.\nWalk URL: ${url}\nEmbed:\n${embedSnippet(url, out.title || id)}`, { id, live: true, url, embed: embedSnippet(url, out.title || id), api: out });
  }),
);

server.registerTool(
  "get_qa_report",
  {
    title: "QA report",
    description: "Automatic scene QA for an apartment: overlapping furniture (overlap), items inside walls (in_wall), flicker / z-fighting (z_fight), floating objects (floating). Sorted high -> medium -> low, each with plan position in metres and a fix hint.",
    inputSchema: {
      id: z.string().min(1).describe("Apartment id slug"),
      min_severity: z.enum(["high", "medium", "low"]).default("low").describe("Only show findings at or above this severity"),
      kind: z.string().optional().describe("Only this kind: overlap, in_wall, z_fight, floating"),
      limit: z.number().int().min(1).max(500).default(40).describe("Max findings to return"),
    },
  },
  safe(async ({ id, min_severity, kind, limit }) => {
    const { apartments } = await getDashboard();
    const a = apartments.find((x) => x.id === id);
    if (!a) throw unknownApt(id, apartments);
    if (!a.qa) return ok(`No QA report for '${id}' yet. It is produced after the Unreal build; run the pipeline first.`, { id, total: 0, findings: [] });
    const all = sortFindings(fullQaFindings(id, a.qa));
    const filtered = all.filter((f) => (SEVERITY_ORDER[f.severity] ?? 9) <= SEVERITY_ORDER[min_severity] && (!kind || f.kind === kind));
    const shown = filtered.slice(0, limit);
    const bySev = a.qa.counts?.by_severity || {};
    const byKind = Object.fromEntries(Object.entries(a.qa.counts || {}).filter(([k, v]) => k !== "by_severity" && typeof v === "number"));
    const head = `QA for ${a.title} [${id}], ${a.qa.generated_at || ""}: ${a.qa.total} findings (${Object.entries(bySev).map(([k, v]) => `${v} ${k}`).join(", ")}); by kind: ${Object.entries(byKind).map(([k, v]) => `${k} ${v}`).join(", ")}.`;
    const note = all.length < (a.qa.total || 0) ? `\n(API returned ${all.length} of ${a.qa.total}; the rest are not exposed by the dashboard.)` : "";
    const more = filtered.length > shown.length ? `\n...and ${filtered.length - shown.length} more (raise limit).` : "";
    return ok(`${head}${note}\nShowing ${shown.length} of ${filtered.length} matching:\n${shown.map((f) => "- " + findingLine(f)).join("\n")}${more}`, { id, generated_at: a.qa.generated_at, total: a.qa.total, bySeverity: bySev, byKind, matching: filtered.length, findings: shown.map(slimFinding) });
  }),
);

const transport = new StdioServerTransport();
await server.connect(transport);
process.stderr.write(`[archviz-mcp] ready (API ${API}, public ${PUBLIC_URL})\n`);

import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const argv = process.argv.slice(2);
const APT_ID = argv.includes("--apt") ? argv[argv.indexOf("--apt") + 1] : "a27";
const CAPTURE_UI = argv.includes("--ui");

// Paths are relative to this repository; override with env vars if needed.
const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const CHROME = process.env.CHROME_BIN || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const API = process.env.ARCHVIZ_API || "http://127.0.0.1:4000";
const WEB = process.env.ARCHVIZ_WEB || "http://localhost:5173";
const OUT_DIR = process.env.SHOTS_DIR ? path.join(process.env.SHOTS_DIR, APT_ID) : path.join(REPO_ROOT, ".shots", APT_ID);
const GAL_DIR = path.join(REPO_ROOT, "web/public/gallery", APT_ID);
fs.mkdirSync(OUT_DIR, { recursive: true });
fs.mkdirSync(GAL_DIR, { recursive: true });

// Ensure active apartment matches APT_ID via proxy
const cfg = await (await fetch(`${API}/api/config`)).json();
if (cfg.aptId !== APT_ID) {
  console.log(`Switching live UE 5.8 residence from ${cfg.aptId} -> ${APT_ID}...`);
  const sw = await (
    await fetch(`${API}/api/apartments/switch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ aptId: APT_ID }),
    })
  ).json();
  console.log("Switch result:", { ok: sw.ok, switchedInstant: sw.switchedInstant, error: sw.error });
  await new Promise((r) => setTimeout(r, 2000));
}

const userDataDir = path.join(os.tmpdir(), `chrome_ps2_${APT_ID}_${Date.now()}`);
const chrome = spawn(CHROME, [
  "--headless=new",
  "--remote-debugging-port=9222",
  `--user-data-dir=${userDataDir}`,
  "--window-size=1920,1080",
  "--autoplay-policy=no-user-gesture-required",
  "--disable-gpu-sandbox",
  "--no-first-run",
  "--no-default-browser-check",
  `${WEB}/`,
], { stdio: "ignore" });

async function waitForTarget() {
  for (let i = 0; i < 30; i++) {
    try {
      const r = await fetch("http://127.0.0.1:9222/json/list");
      const list = await r.json();
      const page = list.find((t) => t.type === "page" && t.url.startsWith(WEB));
      if (page?.webSocketDebuggerUrl) return page.webSocketDebuggerUrl;
    } catch {}
    await new Promise((r) => setTimeout(r, 300));
  }
  throw new Error("Chrome CDP target not ready");
}

const wsUrl = await waitForTarget();
const ws = new WebSocket(wsUrl);
await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });

let seq = 1;
const pending = new Map();
ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) {
    const { res, rej } = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) rej(new Error(msg.error.message));
    else res(msg.result);
  }
};

function cdp(method, params = {}) {
  const id = seq++;
  return new Promise((res, rej) => {
    pending.set(id, { res, rej });
    ws.send(JSON.stringify({ id, method, params }));
  });
}

async function evalJs(expression) {
  const r = await cdp("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  return r?.result?.value;
}

await cdp("Emulation.setDeviceMetricsOverride", { width: 1920, height: 1080, deviceScaleFactor: 1, mobile: false });
await cdp("Page.enable");
await cdp("Runtime.enable");

let videoInfo = null;
for (let i = 0; i < 45; i++) {
  videoInfo = await evalJs(`(() => {
    const v = document.querySelector("video");
    if (!v) return { found: false };
    return { found: true, w: v.videoWidth, h: v.videoHeight, t: v.currentTime, ready: v.readyState };
  })()`);
  if (videoInfo?.w > 0 && videoInfo?.ready >= 2) break;
  await new Promise((r) => setTimeout(r, 500));
}
console.log(`[${APT_ID}] WebRTC Video state:`, videoInfo);

async function grabVideoJpg(destPath) {
  const b64 = await evalJs(`(() => {
    const v = document.querySelector("video");
    if (!v || !v.videoWidth) return null;
    const c = document.createElement("canvas");
    c.width = v.videoWidth;
    c.height = v.videoHeight;
    const ctx = c.getContext("2d");
    ctx.drawImage(v, 0, 0, c.width, c.height);
    return c.toDataURL("image/jpeg", 0.93).split(",")[1];
  })()`);
  if (b64) {
    fs.writeFileSync(destPath, Buffer.from(b64, "base64"));
    console.log(`[${APT_ID}] Saved UE5 frame:`, path.basename(destPath), Math.round(fs.statSync(destPath).size / 1024), "KB");
  }
}

async function grabFullPage(destPath) {
  const { data } = await cdp("Page.captureScreenshot", { format: "jpeg", quality: 92 });
  fs.writeFileSync(destPath, Buffer.from(data, "base64"));
  console.log(`[${APT_ID}] Saved UI shot:`, path.basename(destPath), Math.round(fs.statSync(destPath).size / 1024), "KB");
}

const actors = JSON.parse(fs.readFileSync(path.join(REPO_ROOT, "data/apartments", APT_ID, "ue_meta/ue5_actors.json"), "utf-8"));
const post = (p, b) => fetch(`${API}${p}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) });

if (videoInfo?.w > 0) {
  // Set crisp daylight (14:30) and default finishes
  await post("/api/floor", { id: actors.default_floor });
  await post("/api/wall", { id: actors.default_wall });
  await post("/api/time", { hour: 14.5 });
  await post("/api/walk/activate", {});
  await new Promise((r) => setTimeout(r, 1800));

  const wanted = ["hero_living", "hero_dining", "hero_kitchen", "match_dining", "match_sofa", "hero_bed", "match_bed", "hero_bath_a", "hero_wc", "macro_table_detail"];
  let idx = 1;
  for (const name of wanted) {
    const camIdx = actors.cameras.findIndex((c) => c.name === name);
    if (camIdx < 0) continue;
    await post("/api/camera/teleport", { cameraIndex: camIdx });
    await new Promise((r) => setTimeout(r, 2800));
    await grabVideoJpg(path.join(GAL_DIR, `${String(idx).padStart(2, "0")}_${name}.jpg`));
    if (idx === 1) {
      await grabVideoJpg(path.join(OUT_DIR, `01_living_daylight.jpg`));
    }
    if (name === "hero_kitchen") {
      await grabVideoJpg(path.join(OUT_DIR, `02_kitchen_detail.jpg`));
    }
    idx++;
  }

  // Golden hour + Warsaw sunset window view
  await post("/api/camera/teleport", { cameraIndex: 0 });
  await post("/api/time", { hour: 18.25 });
  await new Promise((r) => setTimeout(r, 3000));
  await grabVideoJpg(path.join(GAL_DIR, "08_golden_hour_warsaw.jpg"));
  await grabVideoJpg(path.join(OUT_DIR, "03_golden_hour_warsaw.jpg"));

  // Night glowing Warsaw skyline + warm interior lamps!
  await post("/api/time", { hour: 21.5 });
  await new Promise((r) => setTimeout(r, 3000));
  await grabVideoJpg(path.join(GAL_DIR, "09_night_skyline_lamps.jpg"));
  await grabVideoJpg(path.join(OUT_DIR, "04_night_skyline_lamps.jpg"));

  // Return to crisp daylight for minimalist UI + Workflow Studio screenshots
  await post("/api/time", { hour: 14.5 });
  await new Promise((r) => setTimeout(r, 2800));

  if (CAPTURE_UI) {
    // 1. Clean 96% unobstructed viewport UI
    await grabFullPage(path.join(OUT_DIR, "ui_minimalist_clean.jpg"));

    // 2. Open Window View popover
    await evalJs(`(() => { [...document.querySelectorAll("button")].find(b => b.textContent.trim() === "Window")?.click(); })()`);
    await new Promise((r) => setTimeout(r, 600));
    await grabFullPage(path.join(OUT_DIR, "ui_window_popover.jpg"));

    // 3. Open Finishes popover + live Walnut + Sage swap
    await evalJs(`(() => { [...document.querySelectorAll("button")].find(b => b.textContent.trim() === "Finishes")?.click(); })()`);
    await post("/api/floor", { id: "walnut_dark" });
    await post("/api/wall", { id: "sage_mist" });
    await new Promise((r) => setTimeout(r, 1500));
    await grabFullPage(path.join(OUT_DIR, "ui_finishes_popover.jpg"));

    // Restore default finishes
    await post("/api/floor", { id: actors.default_floor });
    await post("/api/wall", { id: actors.default_wall });

    // 4. Open Workflow Studio drawer
    await evalJs(`(() => { [...document.querySelectorAll("button")].find(b => b.textContent.trim() === "Workflow")?.click(); })()`);
    await new Promise((r) => setTimeout(r, 700));
    await grabFullPage(path.join(OUT_DIR, "ui_workflow_studio.jpg"));
  }
}

ws.close();
chrome.kill("SIGTERM");
await new Promise((r) => setTimeout(r, 600));
try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch {}
console.log(`[${APT_ID}] CAPTURE COMPLETE!`);

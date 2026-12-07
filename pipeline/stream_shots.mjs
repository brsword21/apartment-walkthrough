// Screenshots from the live UE stream (Pixel Streaming) for selected cameras from ue5_actors.json.
//   node pipeline/stream_shots.mjs <apt> <outDir> <camera1,camera2,...|all> [--keep-cam]
// The camera is set via Remote Control (30010); the image is grabbed from the configurator's <video> element (localhost:5173) in headless Chrome.
// Optional LOOK=file.json: a list of Remote Control calls run after the page loads (live lighting tweaks).
// TakeHighResScreenshot does not write files in -RenderOffscreen mode, hence the grab from the stream.
// Env: PC_HOST = UE machine host/IP (default localhost), PLAYWRIGHT_CORE = playwright-core module path,
//      CHROME_BIN = Chrome executable, APP_URL = configurator URL.
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";
const require = createRequire(import.meta.url);
const PW = process.env.PLAYWRIGHT_CORE || "playwright-core";
const { chromium } = require(PW);

const [apt, outDir, camArg] = process.argv.slice(2);
const HOST = process.env.PC_HOST || "localhost";
const RC = `http://${HOST}:30010`;
const root = path.resolve(path.dirname(new URL(import.meta.url).pathname), "..");
const A = JSON.parse(fs.readFileSync(path.join(root, "data/apartments", apt, "ue_meta/ue5_actors.json"), "utf8"));
const extraFile = path.join(root, "data/apartments", apt, "extra_cameras.json");
const cams = Object.fromEntries([...A.cameras, ...(fs.existsSync(extraFile) ? JSON.parse(fs.readFileSync(extraFile, "utf8")) : [])].map((c) => [c.name, c]));
const names = camArg === "all" ? Object.keys(cams) : camArg.split(",");
const mapName = A.map_path.split("/").pop();
const prefix = `${A.map_path}.${mapName}:PersistentLevel`;
const rc = async (p, body) => {
  const r = await fetch(RC + p, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return r.text();
};
const call = (objectPath, functionName, parameters = {}) => rc("/remote/object/call", { objectPath, functionName, parameters, generateTransaction: false });
const setp = (objectPath, propertyName, v) => rc("/remote/object/property", { objectPath, propertyName, propertyValue: { [propertyName]: v }, access: "WRITE_ACCESS" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

fs.mkdirSync(outDir, { recursive: true });
const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", headless: true, args: ["--autoplay-policy=no-user-gesture-required", "--mute-audio"] });
const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
await page.goto(process.env.APP_URL || "http://localhost:5173/", { waitUntil: "domcontentloaded" });
await page.waitForFunction(() => { const v = document.querySelector("video"); return v && v.videoWidth > 0 && v.currentTime > 0.5; }, null, { timeout: 45000 });
await sleep(2500);
if (process.env.LOOK) for (const op of JSON.parse(fs.readFileSync(process.env.LOOK, "utf8"))) await (op.prop ? setp(op.obj, op.prop, op.val) : call(op.obj, op.fn, op.params));
console.log("stream", await page.evaluate(() => { const v = document.querySelector("video"); return v.videoWidth + "x" + v.videoHeight; }));
await call(`${prefix}.PlayerController_0`, "SetViewTargetWithBlend", { NewViewTarget: A.actors.cine_cam, BlendTime: 0 });
let first = true;
for (const n of names) {
  const c = cams[n];
  if (!c) { console.log("missing camera", n); continue; }
  await call(A.actors.cine_cam, "K2_SetActorLocationAndRotation", { NewLocation: { X: c.location[0], Y: c.location[1], Z: c.location[2] }, NewRotation: { Pitch: c.rotation[0], Yaw: c.rotation[1], Roll: 0 }, bSweep: false, bTeleport: true });
  await setp(A.actors.cine_cam_component, "CurrentFocalLength", Math.max(14, c.lens_mm || 18));
  await setp(A.actors.cine_cam_component, "CurrentAperture", c.aperture || 5.6);
  await sleep(first ? 6000 : 4000);
  first = false;
  const data = await page.evaluate(() => { const v = document.querySelector("video"); const cv = document.createElement("canvas"); cv.width = v.videoWidth; cv.height = v.videoHeight; cv.getContext("2d").drawImage(v, 0, 0); return cv.toDataURL("image/jpeg", 0.92); });
  fs.writeFileSync(path.join(outDir, `${n}.jpg`), Buffer.from(data.split(",")[1], "base64"));
  console.log("ok", n);
}
if (!process.argv.includes("--keep-cam")) await call(`${prefix}.PlayerController_0`, "SetViewTargetWithBlend", { NewViewTarget: `${prefix}.DefaultPawn_0`, BlendTime: 0 });
await browser.close();

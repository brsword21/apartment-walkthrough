import http from "node:http";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { execFile, spawn } from "node:child_process";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, "../..");
// PC_HOST = the GPU machine running UE + the Blender worker (LAN IP, VPN address such as Tailscale, or a cloud host); defaults to this machine
const PC_HOST = process.env.PC_HOST || "localhost";
const RC_PORT = Number(process.env.UE_RC_PORT || 30010);
const RC_WS_PORT = Number(process.env.UE_RC_WS_PORT || 30020);
const PS_PORT = Number(process.env.UE_PS_PORT || 8080);
const WORKER_PORT = Number(process.env.PC_WORKER_PORT || 8765);
const API_PORT = Number(process.env.API_PORT || 4000);
// No authentication: listen on loopback unless API_HOST opens it (e.g. API_HOST=0.0.0.0 behind a firewall or VPN)
const API_HOST = process.env.API_HOST || "127.0.0.1";
const PC_BLENDER_BIN = process.env.PC_BLENDER_BIN || path.join(REPO_ROOT, "pc-bridge/pc-blender");

const APARTMENTS_ROOT = path.join(REPO_ROOT, "data/apartments");
const UPLOADS_ROOT = path.join(REPO_ROOT, "data/uploads");
const GALLERY_ROOT = path.resolve(__dirname, "../public/gallery");

let ACTIVE_APT = process.env.APT_ID || "a27";

const APT_LABELS = {
  a27: { title: "Sample apartment A", subtitle: "59.7 m² · 7F · city skyline view", building: "sample-tower", floor: 7, azimuth: 350 },
  a210: { title: "Sample apartment B", subtitle: "61.0 m² · 4F · park view", building: "mokotow-park", floor: 4, azimuth: 340 },
  loft: { title: "Sample loft", subtitle: "73.4 m² · 3F · city view", building: "sample-building", floor: 3, azimuth: 95 },
};

function loadActors(aptId = ACTIVE_APT) {
  const p = path.join(APARTMENTS_ROOT, aptId, "ue_meta/ue5_actors.json");
  if (!fs.existsSync(p)) return null;
  return JSON.parse(fs.readFileSync(p, "utf-8"));
}

function loadManifest(aptId = ACTIVE_APT) {
  const p = path.join(APARTMENTS_ROOT, aptId, "ue_meta/scene_manifest.json");
  if (!fs.existsSync(p)) return null;
  return JSON.parse(fs.readFileSync(p, "utf-8"));
}

function loadWindowViewMeta(aptId = ACTIVE_APT) {
  const p = path.join(APARTMENTS_ROOT, aptId, "window_view.json");
  if (!fs.existsSync(p)) return null;
  return JSON.parse(fs.readFileSync(p, "utf-8"));
}

function listApartments() {
  if (!fs.existsSync(APARTMENTS_ROOT)) return [];
  const entries = fs.readdirSync(APARTMENTS_ROOT, { withFileTypes: true }).filter((d) => d.isDirectory());
  const out = [];
  for (const d of entries) {
    const id = d.name;
    const actors = loadActors(id);
    if (!actors) continue;
    const manifest = loadManifest(id);
    const wv = loadWindowViewMeta(id);
    const meta = APT_LABELS[id] || {
      title: `Residence ${id.toUpperCase()}`,
      subtitle: `${(manifest?.rooms || []).filter((r) => !r.outdoor).reduce((s, r) => s + (r.m2 || 0), 0).toFixed(1)} m²`,
      building: wv?.building_slug || "sample-tower",
      floor: wv?.floor || 7,
      azimuth: wv?.azimuth_deg || 350,
    };
    out.push({
      id,
      title: meta.title,
      subtitle: meta.subtitle,
      mood: actors.mood || "kora_soft_loft",
      mapPath: actors.map_path,
      building: meta.building,
      floor: meta.floor,
      azimuth: meta.azimuth,
      defaultWindowView: actors.default_window_view || "warsaw_center",
      rooms: actors.rooms || [],
    });
  }
  return out.sort((a, b) => (a.id === "a27" ? -1 : b.id === "a27" ? 1 : a.id.localeCompare(b.id)));
}

// ---------------------------------------------------------------------------
// Live State Mirrored in Server Memory
// ---------------------------------------------------------------------------

const state = {
  aptId: ACTIVE_APT,
  hour: 15.0,
  sun: { azimuth: 54, elevation: 28 },
  windowViewId: "warsaw_center",
  windowPhase: "day",
  floorId: "oak_natural",
  wallId: "archviz_white",
  lights: { ceiling: true, kitchen: true, accent: true },
  doors: {},
  zoom: false,
  tour: { active: false, paused: false, speed: 1, progress: 0, shotIndex: 0, shotLabel: "" },
  compassYaw: 45,
  switching: false,
};

function syncInitialState(aptId = ACTIVE_APT) {
  state.aptId = aptId;
  const actors = loadActors(aptId);
  if (!actors) return;
  state.floorId = actors.default_floor || "oak_natural";
  state.wallId = actors.default_wall || "archviz_white";
  state.windowViewId = actors.default_window_view || (aptId === "a210" ? "warsaw_park" : "warsaw_center");
  state.windowPhase = phaseFromHour(state.hour);
  state.doors = {};
  for (const d of actors.doors || []) {
    state.doors[d.id] = Boolean(d.is_open);
  }
}
syncInitialState();

// ---------------------------------------------------------------------------
// Persistent UE 5.8 RemoteControl WebSocket (30-60 Hz zero-overhead camera!)
// ---------------------------------------------------------------------------

let rcWs = null;
let rcWsReqId = 1;
let rcWsReconnectTimer = null;

function connectRcWs() {
  if (rcWs && (rcWs.readyState === WebSocket.OPEN || rcWs.readyState === WebSocket.CONNECTING)) return;
  try {
    const ws = new WebSocket(`ws://${PC_HOST}:${RC_WS_PORT}`);
    rcWs = ws;
    ws.addEventListener("open", () => {
      console.log(`[archviz-proxy] Persistent UE5 RC WebSocket connected -> ws://${PC_HOST}:${RC_WS_PORT}`);
    });
    ws.addEventListener("close", () => {
      rcWs = null;
      if (!rcWsReconnectTimer) {
        rcWsReconnectTimer = setTimeout(() => {
          rcWsReconnectTimer = null;
          connectRcWs();
        }, 2500);
      }
    });
    ws.addEventListener("error", () => {
      try {
        ws.close();
      } catch {
        // ignore
      }
    });
  } catch {
    rcWs = null;
  }
}
connectRcWs();

function rcWsFire(url, body, verb = "PUT") {
  if (!rcWs || rcWs.readyState !== WebSocket.OPEN) {
    connectRcWs();
    return false;
  }
  try {
    rcWs.send(
      JSON.stringify({
        MessageName: "http",
        Parameters: {
          RequestId: ++rcWsReqId,
          Url: url,
          Verb: verb,
          Body: body,
        },
      })
    );
    return true;
  } catch {
    return false;
  }
}

// ---------------------------------------------------------------------------
// UE 5.8 RemoteControl HTTP Helpers
// ---------------------------------------------------------------------------

async function rcRequest(method, endpoint, body = null, timeoutMs = 2500) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(`http://${PC_HOST}:${RC_PORT}${endpoint}`, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
    const text = await res.text();
    try {
      return { ok: res.ok, status: res.status, data: JSON.parse(text) };
    } catch {
      return { ok: res.ok, status: res.status, data: { raw: text } };
    }
  } catch (err) {
    return { ok: false, status: 503, error: String(err?.message || err) };
  } finally {
    clearTimeout(timer);
  }
}

function rcCall(objectPath, functionName, parameters = {}) {
  return rcRequest("PUT", "/remote/object/call", {
    objectPath,
    functionName,
    parameters,
    generateTransaction: false,
  });
}

function rcBatch(requests) {
  return rcRequest("PUT", "/remote/batch", {
    Requests: requests.map((r, i) => ({
      RequestId: i + 1,
      URL: r.url || "/remote/object/call",
      Verb: r.verb || "PUT",
      Body: r.body,
    })),
  });
}

// Discover runtime PlayerController / PlayerCameraManager / DefaultPawn in -game world
let cachedRuntime = { pc: null, camMgr: null, pawn: null, mapBase: null };

function getMapPrefix(aptId = ACTIVE_APT) {
  const actors = loadActors(aptId);
  const mapPath = actors?.map_path || `/Game/Maps/Apartment_${aptId}`;
  const mapName = mapPath.split("/").pop();
  return `${mapPath}.${mapName}:PersistentLevel`;
}

async function discoverRuntimeObjects(force = false) {
  const prefix = getMapPrefix();
  if (!force && cachedRuntime.pc && cachedRuntime.mapBase === prefix) return cachedRuntime;

  // Check current ACTIVE_APT first, then any other built apartment (handles external launch!)
  const candidates = [prefix, ...listApartments().map((a) => getMapPrefix(a.id)).filter((p) => p !== prefix)];
  for (const pfx of candidates) {
    for (let i = 0; i < 4; i++) {
      const c = `${pfx}.PlayerCameraManager_${i}`;
      const probe = await rcCall(c, "GetCameraRotation", {});
      if (probe.ok) {
        cachedRuntime = {
          pc: `${pfx}.PlayerController_${i}`,
          camMgr: c,
          pawn: `${pfx}.DefaultPawn_${i}`,
          mapBase: pfx,
        };
        return cachedRuntime;
      }
    }
  }
  return cachedRuntime;
}

// ---------------------------------------------------------------------------
// Warsaw Solar & Real Window View Sync
// ---------------------------------------------------------------------------

function phaseFromHour(hour) {
  if (hour >= 20.0 || hour < 5.75) return "night";
  if (hour >= 17.25 || hour < 7.75) return "golden";
  return "day";
}

function warsawSunFromHour(hour) {
  // Smooth architectural daylight sweep tailored to Warsaw (52.23N) + the sample apartments' window axes
  // Morning 06:30 -> East low sun; Noon 13:00 -> High southern sun; Golden 18:30 -> Warm raking sun into living windows; Night -> dim moonlight
  const clamped = Math.max(0, Math.min(24, Number(hour)));
  if (clamped >= 20.5 || clamped < 5.25) {
    return { azimuth: 215, elevation: 18, kelvin: 7400, intensity: 0.22, night: true };
  }
  // Map 5.25..20.5 onto 0..1 daylight arc
  const t = (clamped - 5.25) / (20.5 - 5.25);
  const sinArc = Math.sin(t * Math.PI);
  const elevation = Number((3.5 + sinArc * 52.0).toFixed(1));
  // Sweep azimuth 25° -> 135° so warm rays rake through living & bedroom windows across the day!
  const azimuth = Number((22.0 + t * 112.0).toFixed(1));
  let kelvin = 5600;
  let intensity = 7.4;
  if (elevation < 18) {
    const k = Math.max(0, Math.min(1, (elevation - 3.5) / 14.5));
    kelvin = Math.round(2350 + k * 3250);
    intensity = Number((3.2 + k * 4.2).toFixed(2));
  }
  return { azimuth, elevation, kelvin, intensity, night: false };
}

async function applyWindowBackdrop(viewId = state.windowViewId, phase = state.windowPhase) {
  const actors = loadActors();
  const comps = actors?.actors?.window_backdrop_components || [];
  const mis = actors?.window_view_mis || {};
  state.windowViewId = viewId;
  state.windowPhase = phase;
  if (!comps.length) return { ok: false, error: "No window backdrop mesh in map" };

  const key = `${viewId}_${phase}`;
  const miPath = mis[key] || mis[`${viewId}_day`] || Object.values(mis)[0];
  if (!miPath) return { ok: false, error: `No window MI for ${key}` };

  return rcBatch(
    comps.map((c) => ({
      body: {
        objectPath: c,
        functionName: "SetMaterial",
        parameters: { ElementIndex: 0, Material: miPath },
      },
    }))
  );
}

async function applySun(azimuth, elevation, customKelvin = null, customIntensity = null) {
  const actors = loadActors();
  if (!actors?.actors?.sun) return { ok: false, error: "No sun actor" };
  state.sun = { azimuth: Number(azimuth), elevation: Number(elevation) };

  const elev = Math.max(1.5, Math.min(82, state.sun.elevation));
  let temp = customKelvin ?? 5600;
  let intensity = customIntensity ?? 7.4;
  if (customKelvin == null && elev < 20) {
    const t = Math.max(0, Math.min(1, (elev - 2) / 18));
    temp = Math.round(2400 + t * 3200);
    intensity = Number((3.8 + t * 3.6).toFixed(2));
  }
  // Apartments with stronger daylight (ue5_actors.json: sun_scale) keep that ratio when the hour changes
  intensity = Number((intensity * (actors.sun_scale ?? 1)).toFixed(2));

  const res = await rcBatch([
    {
      body: {
        objectPath: actors.actors.sun,
        functionName: "K2_SetActorRotation",
        parameters: {
          NewRotation: { Pitch: -elev, Yaw: state.sun.azimuth, Roll: 0 },
          bTeleportPhysics: true,
        },
      },
    },
    {
      body: {
        objectPath: actors.actors.sun_component,
        functionName: "SetTemperature",
        parameters: { NewTemperature: temp },
      },
    },
    {
      body: {
        objectPath: actors.actors.sun_component,
        functionName: "SetIntensity",
        parameters: { NewIntensity: intensity },
      },
    },
  ]);
  return res;
}

async function applyTimeOfDay(hour) {
  state.hour = Math.max(0, Math.min(23.9, Number(hour)));
  const solar = warsawSunFromHour(state.hour);
  const phase = phaseFromHour(state.hour);

  const tasks = [
    // sun_azimuth_offset: rotates the sun arc so that during the day it shines through this apartment's main windows
    applySun(solar.azimuth + (loadActors()?.sun_azimuth_offset ?? 0), solar.elevation, solar.kelvin, solar.intensity),
    applyWindowBackdrop(state.windowViewId, phase),
  ];

  // Auto-turn warm interior practical lamps ON at golden/night!
  if (phase === "night" || phase === "golden") {
    for (const g of ["ceiling", "kitchen", "accent"]) {
      if (!state.lights[g]) tasks.push(applyLights(g, true));
    }
  }
  await Promise.all(tasks);
  return {
    ok: true,
    hour: state.hour,
    phase,
    sun: state.sun,
    windowViewId: state.windowViewId,
    lights: state.lights,
  };
}

// ---------------------------------------------------------------------------
// Material, Light, Door & Camera Controls
// ---------------------------------------------------------------------------

async function applyFloor(floorId) {
  const actors = loadActors();
  const preset = actors?.floor_presets?.find((p) => p.id === floorId);
  if (!preset) return { ok: false, error: `Unknown floor preset: ${floorId}` };
  state.floorId = floorId;
  const comps = actors.actors?.floor_wood_components || [];
  if (!comps.length) return { ok: false, error: "No floor components" };
  return rcBatch(
    comps.map((c) => ({
      body: {
        objectPath: c,
        functionName: "SetMaterial",
        parameters: { ElementIndex: 0, Material: preset.mi_path },
      },
    }))
  );
}

async function applyWall(wallId) {
  const actors = loadActors();
  const preset = actors?.wall_presets?.find((p) => p.id === wallId);
  if (!preset) return { ok: false, error: `Unknown wall preset: ${wallId}` };
  state.wallId = wallId;
  const comps = actors.actors?.walls_components || [];
  if (!comps.length) return { ok: false, error: "No wall components" };
  return rcBatch(
    comps.map((c) => ({
      body: {
        objectPath: c,
        functionName: "SetMaterial",
        parameters: { ElementIndex: 0, Material: preset.mi_path },
      },
    }))
  );
}

async function applyLights(group, on) {
  const actors = loadActors();
  const list = actors?.lights?.[group] || [];
  state.lights[group] = Boolean(on);
  if (!list.length) return { ok: true, count: 0 };
  return rcBatch(
    list.map((c) => ({
      body: {
        objectPath: c,
        functionName: "SetVisibility",
        parameters: { bNewVisibility: Boolean(on), bPropagateToChildren: false },
      },
    }))
  );
}

async function animateDoor(doorId, open) {
  const actors = loadActors();
  const door = actors?.doors?.find((d) => d.id === doorId);
  if (!door) return { ok: false, error: `Unknown door: ${doorId}` };
  const fromYaw = state.doors[doorId] ? door.open_yaw : door.closed_yaw;
  const toYaw = open ? door.open_yaw : door.closed_yaw;
  state.doors[doorId] = Boolean(open);

  const steps = 10;
  for (let i = 1; i <= steps; i++) {
    const u = i / steps;
    const ease = 1 - Math.pow(1 - u, 3);
    const yaw = fromYaw + (toYaw - fromYaw) * ease;
    rcWsFire("/remote/object/call", {
      objectPath: door.actor_path,
      functionName: "K2_SetActorRotation",
      parameters: { NewRotation: { Pitch: 0, Yaw: yaw, Roll: 0 }, bTeleportPhysics: true },
      generateTransaction: false,
    });
    await new Promise((r) => setTimeout(r, 22));
  }
  return { ok: true, id: doorId, open: state.doors[doorId] };
}

// Activate ArchvizCineCam as active view target & banish DefaultPawn sphere so it NEVER blocks any camera!
async function activateWalkCamera(initialPose = null) {
  const actors = loadActors();
  const rt = await discoverRuntimeObjects(true);
  if (!actors?.actors?.cine_cam || !rt.pc) {
    return { ok: false, error: "UE runtime or ArchvizCineCam not ready" };
  }
  const sp = actors.spawn_ue || actors.cameras?.[0] || { location: [0, 0, 165], rotation: [0, 0, 0] };
  const pose = initialPose || {
    x: sp.location[0],
    y: sp.location[1],
    z: 165,
    pitch: sp.rotation[0] ?? -4,
    yaw: sp.rotation[1] ?? 0,
  };
  const reqs = [
    {
      body: {
        objectPath: actors.actors.cine_cam,
        functionName: "K2_SetActorLocationAndRotation",
        parameters: {
          NewLocation: { X: pose.x, Y: pose.y, Z: pose.z },
          NewRotation: { Pitch: pose.pitch, Yaw: pose.yaw, Roll: 0 },
          bSweep: false,
          bTeleport: true,
        },
      },
    },
    {
      url: "/remote/object/property",
      body: {
        objectPath: actors.actors.cine_cam_component,
        propertyName: "CurrentFocalLength",
        propertyValue: { CurrentFocalLength: 21.0 },
        access: "WRITE_ACCESS",
      },
    },
    {
      url: "/remote/object/property",
      body: {
        objectPath: actors.actors.cine_cam_component,
        propertyName: "CurrentAperture",
        propertyValue: { CurrentAperture: 5.6 },
        access: "WRITE_ACCESS",
      },
    },
    {
      body: {
        objectPath: rt.pc,
        functionName: "SetViewTargetWithBlend",
        parameters: { NewViewTarget: actors.actors.cine_cam, BlendTime: 0.0, BlendFunc: "VTBlend_Linear" },
      },
    },
  ];
  // Hide & banish DefaultPawn_0 sphere far underground so it never obscures hero_living or any room!
  if (rt.pawn) {
    reqs.push(
      {
        body: {
          objectPath: rt.pawn,
          functionName: "SetActorHiddenInGame",
          parameters: { bNewHidden: true },
        },
      },
      {
        body: {
          objectPath: rt.pawn,
          functionName: "K2_SetActorLocation",
          parameters: { NewLocation: { X: 0, Y: 0, Z: -3000 }, bSweep: false, bTeleport: true },
        },
      }
    );
  }
  await rcBatch(reqs);
  state.compassYaw = pose.yaw;
  return { ok: true, pose, walk_rects_ue: actors.walk_rects_ue || [] };
}

function pushWalkPoseFast(b) {
  const actors = loadActors();
  if (!actors?.actors?.cine_cam) return false;
  const poseBody = {
    objectPath: actors.actors.cine_cam,
    functionName: "K2_SetActorLocationAndRotation",
    parameters: {
      NewLocation: { X: Number(b.x), Y: Number(b.y), Z: Number(b.z) },
      NewRotation: { Pitch: Number(b.pitch), Yaw: Number(b.yaw), Roll: 0 },
      bSweep: false,
      bTeleport: true,
    },
    generateTransaction: false,
  };
  state.compassYaw = Number(b.yaw);
  const sent = rcWsFire("/remote/object/call", poseBody);
  if (!sent) {
    rcCall(poseBody.objectPath, poseBody.functionName, poseBody.parameters).catch(() => {});
  }
  if (b.focalLength != null && actors.actors.cine_cam_component) {
    rcWsFire("/remote/object/property", {
      objectPath: actors.actors.cine_cam_component,
      propertyName: "CurrentFocalLength",
      propertyValue: { CurrentFocalLength: Number(b.focalLength) },
      access: "WRITE_ACCESS",
    });
  }
  if (b.aperture != null && actors.actors.cine_cam_component) {
    rcWsFire("/remote/object/property", {
      objectPath: actors.actors.cine_cam_component,
      propertyName: "CurrentAperture",
      propertyValue: { CurrentAperture: Number(b.aperture) },
      access: "WRITE_ACCESS",
    });
  }
  return true;
}

async function applyZoom(active, focalLength = 52, aperture = 1.8) {
  const actors = loadActors();
  state.zoom = Boolean(active);
  if (!actors?.actors?.cine_cam_component) return { ok: false, error: "No CineCam" };
  return rcBatch([
    {
      url: "/remote/object/property",
      body: {
        objectPath: actors.actors.cine_cam_component,
        propertyName: "CurrentFocalLength",
        propertyValue: { CurrentFocalLength: active ? Number(focalLength) : 21.0 },
        access: "WRITE_ACCESS",
      },
    },
    {
      url: "/remote/object/property",
      body: {
        objectPath: actors.actors.cine_cam_component,
        propertyName: "CurrentAperture",
        propertyValue: { CurrentAperture: active ? Number(aperture) : 5.6 },
        access: "WRITE_ACCESS",
      },
    },
  ]);
}

async function teleportToCamera(camIndex) {
  const actors = loadActors();
  const cam = actors?.cameras?.[camIndex];
  if (!cam) return { ok: false, error: "Invalid camera index" };
  stopTourInternal(false);
  const pose = {
    x: cam.location[0],
    y: cam.location[1],
    z: cam.dof_macro ? cam.location[2] : 165,
    pitch: cam.rotation[0],
    yaw: cam.rotation[1],
  };
  await activateWalkCamera(pose);
  if (cam.dof_macro && actors.actors?.cine_cam_component) {
    await rcBatch([
      {
        url: "/remote/object/property",
        body: {
          objectPath: actors.actors.cine_cam_component,
          propertyName: "CurrentFocalLength",
          propertyValue: { CurrentFocalLength: cam.lens_mm || 58.0 },
          access: "WRITE_ACCESS",
        },
      },
      {
        url: "/remote/object/property",
        body: {
          objectPath: actors.actors.cine_cam_component,
          propertyName: "CurrentAperture",
          propertyValue: { CurrentAperture: 3.2 },
          access: "WRITE_ACCESS",
        },
      },
      {
        url: "/remote/object/property",
        body: {
          objectPath: actors.actors.cine_cam_component,
          propertyName: "FocusSettings",
          propertyValue: {
            FocusSettings: {
              FocusMethod: "Manual",
              ManualFocusDistance: cam.focus_distance_cm || 105.0,
            },
          },
          access: "WRITE_ACCESS",
        },
      },
    ]);
  }
  return { ok: true, pose, camera: cam };
}

// ---------------------------------------------------------------------------
// Live Multi-Apartment Switching (Instant OpenLevel + Launch Fallback!)
// ---------------------------------------------------------------------------

async function switchApartment(aptId) {
  const actors = loadActors(aptId);
  if (!actors) return { ok: false, error: `Apartment '${aptId}' is not built in UE 5.8 yet.` };
  stopTourInternal(false);
  state.switching = true;

  try {
    // 1. Try instant UE 5.8 OpenLevel over RemoteControl (~1.5s, keeps Pixel Streaming 2 alive!)
    const rt = await discoverRuntimeObjects(true);
    let switched = false;
    if (rt.pc && actors.map_path) {
      const r = await rcCall("/Script/Engine.Default__GameplayStatics", "OpenLevel", {
        WorldContextObject: rt.pc,
        LevelName: actors.map_path,
        bAbsolute: true,
        Options: "",
      });
      if (r.ok) {
        // Wait for level load & probe new map's ArchvizCineCam
        for (let i = 0; i < 12; i++) {
          await new Promise((res) => setTimeout(res, 450));
          const probe = await rcCall(actors.actors.cine_cam, "K2_GetActorLocation", {});
          if (probe.ok) {
            switched = true;
            break;
          }
        }
      }
    }

    // 2. Fallback: clean detached restart via launch_stream.py (~12s)
    if (!switched) {
      await new Promise((resolve, reject) => {
        execFile(
          PC_BLENDER_BIN,
          [
            "run",
            "--script", "Scripts/launch_stream.py",
            "-o", path.join(APARTMENTS_ROOT, aptId, "ue_meta/stream_status"),
            path.join(REPO_ROOT, "ue5"),
            "--",
            "--action", "start",
            "--apt", aptId,
          ],
          { timeout: 60000 },
          (err) => (err ? reject(err) : resolve(true))
        );
      });
      await new Promise((res) => setTimeout(res, 1500));
    }

    ACTIVE_APT = aptId;
    cachedRuntime = { pc: null, camMgr: null, pawn: null, mapBase: null };
    syncInitialState(aptId);
    connectRcWs();
    await new Promise((res) => setTimeout(res, 400));
    const walk = await activateWalkCamera();
    return {
      ok: true,
      aptId: ACTIVE_APT,
      switchedInstant: switched,
      actors: loadActors(aptId),
      manifest: loadManifest(aptId),
      windowView: loadWindowViewMeta(aptId),
      gallery: listGallery(aptId),
      state,
      pose: walk.pose || null,
    };
  } catch (err) {
    return { ok: false, error: String(err?.message || err) };
  } finally {
    state.switching = false;
  }
}

// ---------------------------------------------------------------------------
// Smooth Choreographed Cinematic Tour Engine (drives ArchvizCineCam at 20 Hz)
// ---------------------------------------------------------------------------

let tourTimer = null;
const SHOT_DURATION_SEC = 5.5;

function lerp(a, b, t) {
  return a + (b - a) * t;
}

function easeInOutSine(t) {
  return -(Math.cos(Math.PI * t) - 1) / 2;
}

async function updateTourFrame() {
  if (!state.tour.active || state.tour.paused) return;
  const actors = loadActors();
  const cams = (actors?.cameras || []).slice(0, 7);
  if (!cams.length || !actors?.actors?.cine_cam) return;

  const totalDur = cams.length * SHOT_DURATION_SEC;
  const dt = (1 / 20) * state.tour.speed;
  state.tour.progress = (state.tour.progress + dt / totalDur) % 1.0;

  const totalT = state.tour.progress * cams.length;
  const idx = Math.min(cams.length - 1, Math.floor(totalT));
  const localT = totalT - idx;
  const cam = cams[idx];
  const e = easeInOutSine(localT);

  state.tour.shotIndex = idx;
  state.tour.shotLabel = cam.label;

  const yawRad = (cam.rotation[1] * Math.PI) / 180;
  const fwdX = Math.cos(yawRad);
  const fwdY = Math.sin(yawRad);
  const rightX = -fwdY;
  const rightY = fwdX;
  const dollyDist = cam.dof_macro ? 16 : 45;
  const panArc = cam.dof_macro ? 3.5 : 8.0;
  const sideDrift = cam.dof_macro ? 14 : 26;

  pushWalkPoseFast({
    x: cam.location[0] + fwdX * lerp(-dollyDist * 0.4, dollyDist * 0.6, e) + rightX * lerp(-sideDrift, sideDrift, e),
    y: cam.location[1] + fwdY * lerp(-dollyDist * 0.4, dollyDist * 0.6, e) + rightY * lerp(-sideDrift, sideDrift, e),
    z: cam.location[2] + lerp(cam.dof_macro ? -4 : 4, cam.dof_macro ? 4 : -4, e),
    pitch: cam.rotation[0] + lerp(-1.2, 1.2, e),
    yaw: cam.rotation[1] + lerp(-panArc * 0.5, panArc * 0.5, e),
    focalLength: Math.max(18, cam.lens_mm),
    aperture: cam.aperture || (cam.dof_macro ? 1.8 : 5.6),
  });
}

async function startTour() {
  const actors = loadActors();
  const rt = await discoverRuntimeObjects();
  if (!actors?.actors?.cine_cam || !rt.pc) return { ok: false, error: "UE runtime unavailable" };
  state.tour.active = true;
  state.tour.paused = false;
  state.tour.speed = 1;
  await rcCall(rt.pc, "SetViewTargetWithBlend", {
    NewViewTarget: actors.actors.cine_cam,
    BlendTime: 0.4,
    BlendFunc: "VTBlend_Cubic",
  });
  await updateTourFrame();
  if (tourTimer) clearInterval(tourTimer);
  tourTimer = setInterval(() => {
    updateTourFrame().catch(() => {});
  }, 50);
  return { ok: true, tour: state.tour };
}

async function stopTourInternal(resetLens = true) {
  if (tourTimer) {
    clearInterval(tourTimer);
    tourTimer = null;
  }
  state.tour.active = false;
  state.tour.paused = false;
  if (resetLens) {
    await applyZoom(false);
  }
  return { ok: true, tour: state.tour };
}

// ---------------------------------------------------------------------------
// Workflow-as-a-Product Live Orchestrator Runner
// ---------------------------------------------------------------------------

let activeWorkflowProc = null;
let activeWorkflowApt = null;

function readWorkflowStatus(aptId) {
  const p = path.join(APARTMENTS_ROOT, aptId, "workflow_run.json");
  if (!fs.existsSync(p)) return null;
  try {
    return JSON.parse(fs.readFileSync(p, "utf-8"));
  } catch {
    return null;
  }
}

function startWorkflowRun(opts) {
  if (activeWorkflowProc) {
    return { ok: false, error: `Workflow already running for '${activeWorkflowApt}'` };
  }
  const apt = String(opts.apt || "custom").toLowerCase().replace(/[^a-z0-9_-]/g, "");
  // Missing fields come from the apartment's own settings (apartment.json, last run), never from the sample apartment defaults
  const intake = readJsonSafe(path.join(APARTMENTS_ROOT, apt, "apartment.json")) || {};
  const lastMeta = readJsonSafe(path.join(APARTMENTS_ROOT, apt, "workflow_run.json"))?.meta || {};
  const known = APT_LABELS[apt] || {};
  opts = {
    mood: intake.mood ?? lastMeta.mood,
    building: known.building ?? (intake.address ? `addr-${apt}` : lastMeta.building),
    floor: intake.floor ?? known.floor ?? lastMeta.floor,
    azimuth: intake.azimuth ?? known.azimuth ?? lastMeta.azimuth,
    address: intake.address,
    buildingFloors: intake.building_floors,
    ...Object.fromEntries(Object.entries(opts).filter(([, v]) => v !== undefined && v !== null && v !== "")),
  };
  const args = [
    path.join(REPO_ROOT, "pipeline/run_workflow.py"),
    "--apt", apt,
    "--mood", String(opts.mood || "kora_soft_loft"),
    "--building", String(opts.building || "sample-tower"),
    "--floor", String(opts.floor ?? 7),
    "--azimuth", String(opts.azimuth ?? 350),
    "--max-credits", String(opts.maxCredits ?? 15),
  ];
  if (opts.inputPath) args.push("--input", String(opts.inputPath));
  if (opts.address) args.push("--address", String(opts.address));
  if (opts.buildingFloors) args.push("--building-floors", String(opts.buildingFloors));
  if (opts.genViews) args.push("--gen-views", "--view-backend", String(opts.viewBackend || "mflux"));
  if (opts.restage) args.push("--restage");
  if (opts.dryRun) args.push("--dry-run");
  if (opts.noDeploy) args.push("--no-deploy");

  activeWorkflowApt = apt;
  const proc = spawn("python3", args, { cwd: REPO_ROOT });
  activeWorkflowProc = proc;
  proc.stdout.on("data", (d) => process.stdout.write(`[workflow:${apt}] ${d}`));
  proc.stderr.on("data", (d) => process.stderr.write(`[workflow:${apt}] ${d}`));
  proc.on("close", (code) => {
    console.log(`[workflow:${apt}] exited with code ${code}`);
    activeWorkflowProc = null;
  });
  return { ok: true, apt, running: true };
}

// ---------------------------------------------------------------------------
// New apartment (panel wizard and the create_apartment MCP tool)
// ---------------------------------------------------------------------------

const FACING_DEG = { N: 0, NE: 45, E: 90, SE: 135, S: 180, SW: 225, W: 270, NW: 315 };

// Window view: the panorama generator (pipeline/window_view.py). Locally mflux (free, Apple Silicon); in production
// a cloud model (WINDOW_VIEW_BACKEND=fal + FAL_KEY). Without either, the apartment gets the shared panorama.
function viewBackend() {
  const want = process.env.WINDOW_VIEW_BACKEND || (process.env.FAL_KEY ? "fal" : "mflux");
  if (want === "fal") return process.env.FAL_KEY ? "fal" : null;
  const bin = process.env.MFLUX_BIN || "mflux-generate-z-image-turbo";
  const dirs = [...String(process.env.PATH || "").split(":"), path.join(process.env.HOME || "", ".local/bin")];
  return dirs.some((d) => d && fs.existsSync(path.join(d, bin))) || fs.existsSync(bin) ? "mflux" : null;
}

function slugify(t) {
  return String(t || "")
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/ł/g, "l")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40);
}

// Style description (Polish or English) -> closest staging mood (stage_apartment.py); the full text stays in apartment.json for the staging step
function moodFromStyle(style = "") {
  const t = style.toLowerCase();
  if (/japand|skandyn|scandi|nordic|jasn|pale|bielon|whitewash|minimal/.test(t)) return "japandi_calm";
  if (/ciemn|dark|grafit|graphite|charcoal|edytor|editorial/.test(t)) return "dark_editorial";
  if (/mediola|milan|marmur|marble|terakot|terracotta|luksus|luxur|premium/.test(t)) return "milanese";
  if (/orzech|walnut|ciepł|warm|boucl|drewn|wood/.test(t)) return "warm_walnut_boucle";
  return "kora_soft_loft";
}

function saveUpload(dir, file) {
  fs.mkdirSync(dir, { recursive: true });
  const safe = path.basename(String(file.filename || "plik")).replace(/[^a-zA-Z0-9._-]/g, "_");
  const dest = path.join(dir, safe);
  fs.writeFileSync(dest, Buffer.from(String(file.base64 || ""), "base64"));
  return dest;
}

function createApartment(b) {
  const title = String(b.title || "").trim() || String(b.address || "").split(",")[0].trim();
  if (!b.address || !title) return { ok: false, status: 400, error: "Provide an address (and optionally an apartment name)." };
  let id = slugify(b.id || title) || `apartment-${Date.now()}`;
  while (fs.existsSync(path.join(APARTMENTS_ROOT, id))) id = `${id}-${Math.random().toString(36).slice(2, 5)}`;
  const dir = path.join(APARTMENTS_ROOT, id);
  fs.mkdirSync(path.join(dir, "plans"), { recursive: true });
  // floor plans: the first PDF/DWG/DXF/image goes to the parser, the rest are kept as reference material
  const plans = [];
  for (const f of b.plans || (b.plan ? [b.plan] : [])) plans.push(saveUpload(path.join(dir, "plans"), f));
  for (const pth of b.planPaths || (b.planPath ? [b.planPath] : [])) {
    if (fs.existsSync(pth)) {
      const dest = path.join(dir, "plans", path.basename(pth));
      fs.copyFileSync(pth, dest);
      plans.push(dest);
    }
  }
  if (!plans.length) return { ok: false, status: 400, error: "Add at least one floor plan (PDF, DWG, DXF or a photo of the plan)." };
  const photos = [];
  for (const f of b.photos || []) photos.push(saveUpload(path.join(dir, "photos"), f));
  for (const pth of b.photoPaths || []) {
    if (fs.existsSync(pth)) {
      fs.mkdirSync(path.join(dir, "photos"), { recursive: true });
      const dest = path.join(dir, "photos", path.basename(pth));
      fs.copyFileSync(pth, dest);
      photos.push(dest);
    }
  }
  const facing = String(b.windowsFacing || "").toUpperCase();
  const azimuth = Number.isFinite(Number(b.azimuth)) && b.azimuth !== "" && b.azimuth != null ? Number(b.azimuth) : FACING_DEG[facing] ?? 90;
  const floor = Number.parseInt(b.floor, 10) || 0;
  const style = String(b.style || "").trim();
  const mood = b.mood || moodFromStyle(style);
  const apartment = {
    id,
    title,
    address: String(b.address).trim(),
    floor,
    building_floors: Number.parseInt(b.buildingFloors, 10) || null,
    windows_facing: facing || null,
    azimuth,
    style,
    mood,
    plans: plans.map((p) => path.basename(p)),
    photos: photos.map((p) => path.basename(p)),
    created_at: new Date().toISOString(),
  };
  fs.writeFileSync(path.join(dir, "apartment.json"), JSON.stringify(apartment, null, 1));
  const primary = plans.find((p) => /\.(pdf|dxf)$/i.test(p)) || plans[0];
  const run = startWorkflowRun({
    apt: id,
    mood,
    building: `addr-${id}`,
    address: apartment.address,
    buildingFloors: apartment.building_floors,
    floor,
    azimuth,
    inputPath: primary,
    genViews: Boolean(viewBackend()) && !b.dryRun,
    viewBackend: viewBackend(),
    dryRun: Boolean(b.dryRun),
  });
  return { ok: true, id, apartment, run };
}

// ---------------------------------------------------------------------------
// Sketch (2D plan) and developer panel
// ---------------------------------------------------------------------------

function readJsonSafe(p) {
  try {
    return JSON.parse(fs.readFileSync(p, "utf-8"));
  } catch {
    return null;
  }
}

// Plan for the sketch in the buyer's view: rooms (floor rectangles), walls, doors, windows; plan metres.
// UE coordinates in cm: x = 100·(x − width/2), y = 100·(y − depth/2).
function loadSketch(aptId = ACTIVE_APT) {
  const plan = readJsonSafe(path.join(APARTMENTS_ROOT, aptId, "plan.json"));
  if (!plan) return null;
  const walls = [];
  for (const polys of Object.values(plan.walls || {})) for (const poly of polys) walls.push(poly);
  // Original unit sheet (pipeline/plan_sheet.py): the source PDF as an image + plan metres -> PDF points.
  // Optional: sample apartments ship without it, readJsonSafe returns null and the drawn sketch is used.
  const sheetMeta = readJsonSafe(path.join(APARTMENTS_ROOT, aptId, "plan_sheet.json"));
  // overlay (rooms, "you are here") only when the sheet scale matches the plan; otherwise the drawn sketch
  const sheet = sheetMeta?.scale_matches_plan ? { ...sheetMeta, url: `/apt-files/${aptId}/plan/${sheetMeta.image}` } : null;
  return {
    sheet,
    size_m: plan.size_m,
    rooms: (plan.rooms || []).map((r) => ({
      n: r.n,
      name: r.name,
      m2: r.stated_m2 ?? r.computed_m2,
      outdoor: Boolean(r.outdoor),
      rects: r.floor_rects || [],
      centroid: r.centroid,
      bbox: r.bbox,
    })),
    walls,
    doors: (plan.doors || []).map((d) => ({ hinge: d.hinge, end: d.end })),
    windows: (plan.windows || []).map((w) => ({ a: w.a, b: w.b })),
  };
}

let ceilingActorsCache = { apt: null, paths: [] };
async function findCeilingActors() {
  const actors = loadActors();
  if (actors?.actors?.ceiling_actors?.length) return actors.actors.ceiling_actors;
  if (ceilingActorsCache.apt === ACTIVE_APT && ceilingActorsCache.paths.length) return ceilingActorsCache.paths;
  const map = actors?.map_path;
  if (!map) return [];
  const prefix = `${map}.${map.split("/").pop()}:PersistentLevel`;
  const found = [];
  for (let i = 0; i < 16; i++) {
    const r = await rcRequest("PUT", "/remote/object/property", { objectPath: `${prefix}.StaticMeshActor_${i}.StaticMeshComponent0`, propertyName: "StaticMesh", access: "READ_ACCESS" }, 1500);
    const mesh = r?.data?.StaticMesh || r?.json?.StaticMesh || "";
    if (String(mesh).includes("shell_ceiling")) found.push(`${prefix}.StaticMeshActor_${i}`);
  }
  ceilingActorsCache = { apt: ACTIVE_APT, paths: found };
  return found;
}

// Buyer's view mode: walk (walkthrough) or plan3d (top-down model without a ceiling). In plan3d the client sets the camera
// through the pose channel (orbit around the apartment centre); here we only handle the ceiling and focal length.
async function applyViewMode(mode) {
  const actors = loadActors();
  const ceilings = await findCeilingActors();
  const hide = mode === "plan3d";
  const reqs = ceilings.map((a) => ({ body: { objectPath: a, functionName: "SetActorHiddenInGame", parameters: { bNewHidden: hide } } }));
  if (actors?.actors?.cine_cam_component) {
    reqs.push({
      url: "/remote/object/property",
      body: { objectPath: actors.actors.cine_cam_component, propertyName: "CurrentFocalLength", propertyValue: { CurrentFocalLength: hide ? 26.0 : 21.0 }, access: "WRITE_ACCESS" },
    });
  }
  await rcBatch(reqs);
  state.viewMode = mode;
  return { ok: true, mode, ceilings: ceilings.length };
}

function fileInfo(p) {
  try {
    const st = fs.statSync(p);
    return { exists: true, mtime: st.mtime.toISOString(), kb: Math.round(st.size / 1024) };
  } catch {
    return { exists: false };
  }
}

// Developer panel: the state of each apartment read from the files in data/apartments/<id> (no guessing).
function buildDashboard() {
  const apts = [];
  let hfAccount = null;
  const listed = new Map(listApartments().map((a) => [a.id, a]));
  const ids = fs.existsSync(APARTMENTS_ROOT)
    ? fs.readdirSync(APARTMENTS_ROOT, { withFileTypes: true }).filter((d) => d.isDirectory() && /^[\w-]+$/.test(d.name)).map((d) => d.name)
    : [];
  for (const id of ids) {
    const intake = readJsonSafe(path.join(APARTMENTS_ROOT, id, "apartment.json"));
    if (!listed.has(id) && !intake && !fs.existsSync(path.join(APARTMENTS_ROOT, id, "workflow_run.json"))) continue;
    const a = listed.get(id) || { id, title: intake?.title || id, subtitle: [intake?.address, intake?.floor != null ? `floor ${intake.floor}` : null].filter(Boolean).join(" · ") };
    if (intake?.title) a.title = intake.title;
    const dir = path.join(APARTMENTS_ROOT, a.id);
    const run = readJsonSafe(path.join(dir, "workflow_run.json"));
    const hf = readJsonSafe(path.join(dir, "higgsfield_assets/higgsfield_manifest.json"));
    if (hf?.account_status) hfAccount = hf.account_status;
    const props = readJsonSafe(path.join(dir, "props/props_manifest.json"));
    const qa = readJsonSafe(path.join(dir, "ue_meta/qa_review.json"));
    const actors = loadActors(a.id);
    const manifest = loadManifest(a.id);
    const wvDir = path.join(dir, "window_views");
    const windowViews = fs.existsSync(wvDir)
      ? fs.readdirSync(wvDir).filter((f) => /\.(jpe?g|png|webp)$/i.test(f) && !/_old\./.test(f)).map((f) => ({ file: f, url: `/apt-files/${a.id}/window_views/${f}`, ...fileInfo(path.join(wvDir, f)) }))
      : [];
    const used = Object.values(props?.models || []).filter((m) => true);
    const licences = {};
    for (const m of props?.models || []) licences[m.license || "?"] = (licences[m.license || "?"] || 0) + 1;
    const hfItems = [...Object.values(hf?.models_3d || {}), ...Object.values(hf?.textures || {})];
    const hfCredits = hfItems.reduce((s, it) => s + (Number(it?.credits ?? it?.cost_credits ?? 0) || 0), 0);
    apts.push({
      id: a.id,
      intake: intake ? { address: intake.address, floor: intake.floor, windows_facing: intake.windows_facing, azimuth: intake.azimuth, style: intake.style, plans: intake.plans, photos: intake.photos, created_at: intake.created_at } : null,
      running: activeWorkflowApt === a.id && Boolean(activeWorkflowProc),
      title: a.title,
      subtitle: a.subtitle,
      live: a.id === ACTIVE_APT,
      rooms: (manifest?.rooms || []).length,
      areaM2: Number((manifest?.rooms || []).filter((r) => !r.outdoor).reduce((s, r) => s + (r.m2 || 0), 0).toFixed(1)),
      run: run
        ? { status: run.status, started_at: run.started_at, finished_at: run.finished_at, updated_at: run.updated_at, error: run.error, credits_used: run.credits_used, stages: (run.stages || []).map((st) => ({ id: st.id, label: st.label, status: st.status, duration_s: st.duration_s, summary: st.summary, started_at: st.started_at })) }
        : null,
      build: { actors: fileInfo(path.join(dir, "ue_meta/ue5_actors.json")), walkGrid: Boolean(actors?.walk_grid), cameras: (actors?.cameras || []).length },
      higgsfield: hf ? { models: Object.keys(hf.models_3d || {}).length, textures: Object.keys(hf.textures || {}).length, creditsLogged: hfCredits } : null,
      props: props ? { models: (props.models || []).length, polyhaven: (props.polyhaven || []).length, art: (props.art || []).length, licences, credits: (props.models || []).filter((m) => /Attribution/i.test(m.license || "")).map((m) => ({ title: m.title, author: m.author, url: m.url })) } : null,
      qa: qa ? { generated_at: qa.generated_at, counts: qa.counts, total: (qa.findings || []).length, high: (qa.findings || []).filter((f) => f.severity === "high").length, findings: (qa.findings || []).slice(0, 300) } : null,
      windowViews,
      windowViewMeta: loadWindowViewMeta(a.id),
      gallery: listGallery(a.id).slice(0, 8),
    });
  }
  const m = /([\d.]+)\s*credits/i.exec(hfAccount || "");
  return { generated_at: new Date().toISOString(), higgsfield: { account: hfAccount, remaining: m ? Number(m[1]) : null, plan: /starter/i.test(hfAccount || "") ? "Starter" : null }, apartments: apts };
}

// ---------------------------------------------------------------------------
// Gallery, Health & HTTP Helpers
// ---------------------------------------------------------------------------

function listGallery(aptId = ACTIVE_APT) {
  const dir = path.join(GALLERY_ROOT, aptId);
  if (!fs.existsSync(dir)) return [];
  return fs
    .readdirSync(dir)
    .filter((f) => /\.(png|jpe?g|webp)$/i.test(f))
    .sort()
    .map((f) => ({
      id: f.replace(/\.[^.]+$/, ""),
      label: f
        .replace(/^\d+_/, "")
        .replace(/\.[^.]+$/, "")
        .replace(/_/g, " ")
        .replace(/\b\w/g, (c) => c.toUpperCase()),
      url: `/gallery/${aptId}/${f}`,
    }));
}

async function getGpuHealth() {
  try {
    const r = await fetch(`http://${PC_HOST}:${WORKER_PORT}/health`, { signal: AbortSignal.timeout(1500) });
    if (!r.ok) return null;
    return await r.json();
  } catch {
    return null;
  }
}

function readJsonBody(req, maxBytes = 25 * 1024 * 1024) {
  return new Promise((resolve) => {
    const chunks = [];
    let total = 0;
    req.on("data", (chunk) => {
      total += chunk.length;
      if (total <= maxBytes) chunks.push(chunk);
    });
    req.on("end", () => {
      try {
        const raw = Buffer.concat(chunks).toString("utf-8");
        resolve(raw ? JSON.parse(raw) : {});
      } catch {
        resolve({});
      }
    });
  });
}

function sendJson(res, status, data) {
  res.writeHead(status, {
    "Content-Type": "application/json",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET,POST,PUT,OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
  });
  res.end(JSON.stringify(data));
}

// ---------------------------------------------------------------------------
// HTTP Server
// ---------------------------------------------------------------------------

const server = http.createServer(async (req, res) => {
  if (req.method === "OPTIONS") {
    res.writeHead(204, {
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Methods": "GET,POST,PUT,OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type",
    });
    return res.end();
  }

  const url = new URL(req.url || "/", `http://127.0.0.1:${API_PORT}`);

  // Static gallery images
  if (url.pathname.startsWith("/gallery/")) {
    const rel = url.pathname.replace(/^\/gallery\//, "");
    const fp = path.join(GALLERY_ROOT, rel);
    if (fp.startsWith(GALLERY_ROOT) && fs.existsSync(fp) && fs.statSync(fp).isFile()) {
      const ext = path.extname(fp).toLowerCase();
      const mime = ext === ".png" ? "image/png" : ext === ".webp" ? "image/webp" : "image/jpeg";
      res.writeHead(200, { "Content-Type": mime, "Cache-Control": "no-cache" });
      return fs.createReadStream(fp).pipe(res);
    }
    return sendJson(res, 404, { error: "Gallery image not found" });
  }

  // Static window view thumbnails for preview in Window popover
  if (url.pathname.startsWith("/window-views/")) {
    const rel = path.basename(url.pathname);
    const fp = path.join(REPO_ROOT, "data/window_views", rel);
    if (fs.existsSync(fp) && fs.statSync(fp).isFile()) {
      res.writeHead(200, { "Content-Type": "image/jpeg", "Cache-Control": "public, max-age=300" });
      return fs.createReadStream(fp).pipe(res);
    }
    return sendJson(res, 404, { error: "Window view image not found" });
  }

  if (req.method === "GET" && url.pathname === "/api/dashboard") {
    return sendJson(res, 200, buildDashboard());
  }

  if (req.method === "POST" && url.pathname === "/api/apartments") {
    const b = await readJsonBody(req, 300 * 1024 * 1024); // floor plans and photos in base64
    const out = createApartment(b);
    return sendJson(res, out.ok ? 200 : out.status || 400, out);
  }

  if (req.method === "POST" && url.pathname === "/api/window-view/generate") {
    const b = await readJsonBody(req);
    const apt = String(b.apt || ACTIVE_APT).replace(/[^\w-]/g, "");
    const intake = readJsonSafe(path.join(APARTMENTS_ROOT, apt, "apartment.json")) || {};
    const wvMeta = loadWindowViewMeta(apt) || {};
    const known = APT_LABELS[apt]?.building;
    const args = [path.join(REPO_ROOT, "pipeline/window_view.py"), "--building", known || `addr-${apt}`, "--floor", String(intake.floor ?? wvMeta.floor ?? 3), "--azimuth", String(intake.azimuth ?? wvMeta.azimuth_deg ?? 90), "--out-dir", path.join(APARTMENTS_ROOT, apt, "window_views"), "--generate"];
    const address = b.address || intake.address;
    if (address) args.push("--address", String(address));
    const backend = viewBackend();
    if (!backend) return sendJson(res, 400, { ok: false, error: "No window view generator: install mflux (local) or set WINDOW_VIEW_BACKEND=fal and FAL_KEY (SETUP.md)." });
    args.push("--backend", backend);
    const proc = spawn("python3", args, { cwd: REPO_ROOT });
    let outTxt = "";
    proc.stdout.on("data", (d) => (outTxt += d));
    proc.on("close", (code) => {
      if (code === 0) fs.writeFileSync(path.join(APARTMENTS_ROOT, apt, "window_view.json"), outTxt.slice(outTxt.indexOf("{")));
      console.log(`[window-view:${apt}] exited ${code}`);
    });
    return sendJson(res, 202, { ok: true, apt, started: true, note: "Generation takes about 1 minute; then rebuild the scene to get it into the walkthrough." });
  }

  if (req.method === "POST" && url.pathname === "/api/view-mode") {
    const b = await readJsonBody(req);
    return sendJson(res, 200, await applyViewMode(b.mode === "plan3d" ? "plan3d" : "walk"));
  }

  // Apartment files for the panel (window views and QA previews only)
  if (req.method === "GET" && url.pathname.startsWith("/apt-files/")) {
    const parts = url.pathname.split("/").filter(Boolean);
    const [, aptId, sub, file] = parts;
    if (/^[\w-]+$/.test(aptId || "") && ["window_views", "ue_meta", "plan"].includes(sub) && /^[\w.-]+\.(jpe?g|png|webp)$/i.test(file || "")) {
      const fp = sub === "plan" ? path.join(APARTMENTS_ROOT, aptId, path.basename(file)) : path.join(APARTMENTS_ROOT, aptId, sub, file);
      if (fs.existsSync(fp)) {
        res.writeHead(200, { "Content-Type": /png$/i.test(fp) ? "image/png" : "image/jpeg", "Cache-Control": "no-cache" });
        return fs.createReadStream(fp).pipe(res);
      }
    }
    res.writeHead(404);
    return res.end();
  }

  // Bootstrap config
  if (req.method === "GET" && url.pathname === "/api/config") {
    const [rcInfo, gpu] = await Promise.all([rcRequest("GET", "/remote/info", null, 1200), getGpuHealth()]);
    return sendJson(res, 200, {
      aptId: ACTIVE_APT,
      apartments: listApartments(),
      signallingUrl: `ws://${PC_HOST}:${PS_PORT}`,
      signallingHttpUrl: `http://${PC_HOST}:${PS_PORT}`,
      pcHost: PC_HOST,
      rcConnected: rcInfo.ok,
      rcWsConnected: Boolean(rcWs && rcWs.readyState === WebSocket.OPEN),
      gpu,
      actors: loadActors(),
      manifest: loadManifest(),
      windowView: loadWindowViewMeta(),
      sketch: loadSketch(),
      gallery: listGallery(),
      state,
    });
  }

  // Multi-apartment list & live switch
  if (req.method === "GET" && url.pathname === "/api/apartments") {
    return sendJson(res, 200, { active: ACTIVE_APT, apartments: listApartments() });
  }

  if (req.method === "POST" && url.pathname === "/api/apartments/switch") {
    const b = await readJsonBody(req);
    const out = await switchApartment(String(b.aptId || "a27"));
    return sendJson(res, out.ok ? 200 : 400, out);
  }

  // Grounded walk camera activation & 35 Hz pose stream
  if (req.method === "POST" && url.pathname === "/api/walk/activate") {
    const b = await readJsonBody(req);
    const out = await activateWalkCamera(b.pose || null);
    return sendJson(res, 200, out);
  }

  if (req.method === "POST" && url.pathname === "/api/walk/pose") {
    const b = await readJsonBody(req);
    // ?mirror=1: the browser already sent the pose to UE over WebSocket; the proxy only records the state (compass)
    if (url.searchParams.get("mirror") === "1") {
      state.compassYaw = Number(b.yaw);
      return sendJson(res, 200, { ok: true });
    }
    const ok = pushWalkPoseFast(b);
    return sendJson(res, 200, { ok });
  }

  // Solar time-of-day (6..23) + synchronized Warsaw window view Day/Golden/Night
  if (req.method === "POST" && url.pathname === "/api/time") {
    const b = await readJsonBody(req);
    const out = await applyTimeOfDay(b.hour ?? state.hour);
    return sendJson(res, 200, out);
  }

  if (req.method === "POST" && url.pathname === "/api/sun") {
    const b = await readJsonBody(req);
    const out = await applySun(b.azimuth ?? state.sun.azimuth, b.elevation ?? state.sun.elevation);
    return sendJson(res, 200, { ...out, sun: state.sun });
  }

  // Real Warsaw Window View switching & GPS landmark computation
  if (req.method === "POST" && url.pathname === "/api/window-view") {
    const b = await readJsonBody(req);
    const viewId = String(b.viewId || state.windowViewId);
    const phase = String(b.phase || phaseFromHour(state.hour));
    const out = await applyWindowBackdrop(viewId, phase);
    return sendJson(res, 200, { ...out, windowViewId: state.windowViewId, windowPhase: state.windowPhase });
  }

  if (req.method === "GET" && url.pathname === "/api/window-view/compute") {
    const building = url.searchParams.get("building") || "sample-tower";
    const floor = url.searchParams.get("floor") || "7";
    const azimuth = url.searchParams.get("azimuth") || "350";
    const hour = url.searchParams.get("hour") || String(state.hour);
    const script = path.join(REPO_ROOT, "pipeline/window_view.py");
    execFile("python3", [script, "--building", building, "--floor", floor, "--azimuth", azimuth, "--hour", hour], (err, stdout, stderr) => {
      if (err) return sendJson(res, 500, { ok: false, error: stderr || err.message });
      try {
        return sendJson(res, 200, { ok: true, ...JSON.parse(stdout) });
      } catch {
        return sendJson(res, 500, { ok: false, error: "Invalid JSON from window_view.py" });
      }
    });
    return;
  }

  // Floor, Wall, Lights, Doors, Zoom, Teleport, Tour
  if (req.method === "POST" && url.pathname === "/api/floor") {
    const b = await readJsonBody(req);
    const out = await applyFloor(b.id);
    return sendJson(res, 200, { ...out, floorId: state.floorId });
  }

  if (req.method === "POST" && url.pathname === "/api/wall") {
    const b = await readJsonBody(req);
    const out = await applyWall(b.id);
    return sendJson(res, 200, { ...out, wallId: state.wallId });
  }

  if (req.method === "POST" && url.pathname === "/api/lights") {
    const b = await readJsonBody(req);
    const out = await applyLights(b.group, b.on);
    return sendJson(res, 200, { ...out, lights: state.lights });
  }

  if (req.method === "POST" && url.pathname === "/api/door") {
    const b = await readJsonBody(req);
    const out = await animateDoor(b.id, b.open);
    return sendJson(res, 200, { ...out, doors: state.doors });
  }

  if (req.method === "POST" && url.pathname === "/api/zoom") {
    const b = await readJsonBody(req);
    const out = await applyZoom(b.active, b.focalLength ?? 52, b.aperture ?? 1.8);
    return sendJson(res, 200, { ...out, zoom: state.zoom });
  }

  if (req.method === "POST" && url.pathname === "/api/camera/teleport") {
    const b = await readJsonBody(req);
    const out = await teleportToCamera(Number(b.cameraIndex ?? 0));
    return sendJson(res, 200, out);
  }

  if (req.method === "POST" && url.pathname === "/api/tour") {
    const b = await readJsonBody(req);
    if (b.mode === "start") return sendJson(res, 200, await startTour());
    if (b.mode === "stop") return sendJson(res, 200, await stopTourInternal(true));
    if (b.mode === "pause") {
      state.tour.paused = true;
      return sendJson(res, 200, { ok: true, tour: state.tour });
    }
    if (b.mode === "resume") {
      state.tour.paused = false;
      return sendJson(res, 200, { ok: true, tour: state.tour });
    }
    if (b.mode === "speed") {
      state.tour.speed = Number(b.speed || 1);
      return sendJson(res, 200, { ok: true, tour: state.tour });
    }
    if (b.mode === "seek") {
      state.tour.progress = Math.max(0, Math.min(0.999, Number(b.progress ?? 0)));
      await updateTourFrame();
      return sendJson(res, 200, { ok: true, tour: state.tour });
    }
    if (b.mode === "replay") {
      state.tour.progress = 0;
      state.tour.paused = false;
      await updateTourFrame();
      return sendJson(res, 200, { ok: true, tour: state.tour });
    }
    return sendJson(res, 400, { error: "Unknown tour mode" });
  }

  // Workflow-as-a-Product Studio Endpoints
  if (req.method === "POST" && url.pathname === "/api/workflow/upload") {
    const b = await readJsonBody(req);
    if (!b.filename || !b.base64) return sendJson(res, 400, { ok: false, error: "Missing filename or base64" });
    fs.mkdirSync(UPLOADS_ROOT, { recursive: true });
    const safe = path.basename(String(b.filename)).replace(/[^a-zA-Z0-9._-]/g, "_");
    const dest = path.join(UPLOADS_ROOT, `${Date.now()}_${safe}`);
    fs.writeFileSync(dest, Buffer.from(String(b.base64), "base64"));
    return sendJson(res, 200, { ok: true, inputPath: dest, filename: safe });
  }

  if (req.method === "POST" && url.pathname === "/api/workflow/run") {
    const b = await readJsonBody(req);
    const out = startWorkflowRun(b);
    return sendJson(res, out.ok ? 200 : 409, out);
  }

  if (req.method === "GET" && url.pathname === "/api/workflow/status") {
    const apt = url.searchParams.get("apt") || activeWorkflowApt || ACTIVE_APT;
    const run = readWorkflowStatus(apt);
    return sendJson(res, 200, {
      ok: true,
      running: Boolean(activeWorkflowProc),
      activeApt: activeWorkflowApt,
      runningApt: activeWorkflowProc ? activeWorkflowApt : null,
      run,
      apartments: listApartments(),
    });
  }

  if (req.method === "GET" && url.pathname === "/api/compass") {
    return sendJson(res, 200, { ok: true, yaw: state.compassYaw, tour: state.tour });
  }

  // Raw RemoteControl passthrough
  if (url.pathname.startsWith("/api/rc/")) {
    const sub = "/remote/" + url.pathname.slice("/api/rc/".length);
    const b = req.method === "GET" ? null : await readJsonBody(req);
    const out = await rcRequest(req.method, sub, b);
    return sendJson(res, out.status || 200, out.data || out);
  }

  sendJson(res, 404, { error: "Not found" });
});

// Persistent camera pose channel from the browser (WebSocket /api/pose-ws, no dependencies): each text frame is JSON
// {x, y, z, pitch, yaw}, forwarded in order to UE over the persistent Remote Control WebSocket. Replaces a POST per frame.
server.on("upgrade", (req, socket) => {
  const u = new URL(req.url, "http://localhost");
  if (u.pathname !== "/api/pose-ws" || !req.headers["sec-websocket-key"]) {
    socket.destroy();
    return;
  }
  const accept = crypto
    .createHash("sha1")
    .update(req.headers["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11")
    .digest("base64");
  socket.write(
    "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n" +
      `Sec-WebSocket-Accept: ${accept}\r\n\r\n`
  );
  socket.setNoDelay(true);
  let buf = Buffer.alloc(0);
  socket.on("data", (chunk) => {
    buf = Buffer.concat([buf, chunk]);
    while (buf.length >= 2) {
      const op = buf[0] & 0x0f;
      const masked = (buf[1] & 0x80) !== 0;
      let len = buf[1] & 0x7f;
      let off = 2;
      if (len === 126) {
        if (buf.length < 4) return;
        len = buf.readUInt16BE(2);
        off = 4;
      } else if (len === 127) {
        socket.destroy();
        return;
      }
      const need = off + (masked ? 4 : 0) + len;
      if (buf.length < need) return;
      let payload = buf.subarray(off + (masked ? 4 : 0), need);
      if (masked) {
        const mask = buf.subarray(off, off + 4);
        payload = Buffer.from(payload.map((b, i) => b ^ mask[i & 3]));
      }
      buf = buf.subarray(need);
      if (op === 0x8) {
        socket.end(Buffer.from([0x88, 0x00]));
        return;
      }
      if (op === 0x9) {
        socket.write(Buffer.concat([Buffer.from([0x8a, payload.length]), payload]));
        continue;
      }
      if (op === 0x1) {
        try {
          pushWalkPoseFast(JSON.parse(payload.toString("utf8")));
        } catch {
          // bad frame: skip it
        }
      }
    }
  });
  socket.on("error", () => socket.destroy());
});

server.listen(API_PORT, API_HOST, () => {
  console.log(`[archviz-proxy] Listening on http://${API_HOST}:${API_PORT} -> UE5 RC ${PC_HOST}:${RC_PORT} (WS ${RC_WS_PORT}), PS2 ${PC_HOST}:${PS_PORT}`);
});

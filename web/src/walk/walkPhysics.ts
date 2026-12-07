/**
 * Grounded first-person walk & look physics, ported from the author's earlier room-planner viewer
 * (walk constants and look handling), adapted to Unreal Engine 5.8 cm units.
 *
 * - Eye height strictly locked to EYE = 165 cm (no flying through ceilings or diving into floors!)
 * - WASD + Arrow keys walk (140 cm/s), Shift sprint (320 cm/s), Space jump (300 cm/s, gravity 980 cm/s²) + bunny hop
 * - Smooth horizontal wall sliding against the walk grid computed from scene geometry (walls, glass, furniture),
 *   falling back to walk_rects_ue when an apartment has no grid yet
 * - Look via: click pointer-lock (Esc unlocks) OR click-drag without lock OR two-finger trackpad scroll
 * - Hold RMB for optical Bokeh zoom
 */

import type { WalkPose } from "../types";

export const WALK_CONST = {
  EYE: 165, // cm eye height
  WALK: 140, // cm/s
  SPRINT: 320, // cm/s
  JUMP_V: 300, // cm/s
  GRAVITY: 980, // cm/s^2
  HOP_WINDOW: 0.12, // s
  HOP_GAIN: 1.07,
  MAX_HOP: 700, // cm/s
  FRICTION: 20, // /s (the stream adds about 0.2 s of latency, so movement responds and stops at once; about 7 cm to stop)
  WALL_REACH: 20, // cm
  DOOR_BRIDGE: 18, // cm expansion so room-to-room doorway seams stay seamlessly walkable
  PITCH_MAX: 76, // deg
  SENS_LOCK: 0.12, // deg/px in pointer lock
  SENS_DRAG: 0.19, // deg/px when dragging
  SENS_WHEEL: 0.11, // deg/px two-finger trackpad scroll
} as const;

export type WalkRect = [number, number, number, number]; // [x0, y0, x1, y1] in UE cm

/** Walk map from the Blender export (pipeline/export_for_ue5.py: build_walk_grid), in UE cm. */
export interface WalkGridData {
  origin_ue: [number, number];
  cell_cm: number;
  w: number;
  h: number;
  body_cm?: number;
  bits: string; // base64, numpy.packbits (most significant bit first), rows along the UE Y axis
}

export interface WalkGrid {
  u0: number;
  v0: number;
  cell: number;
  w: number;
  h: number;
  bits: Uint8Array;
}

export function decodeWalkGrid(g?: WalkGridData | null): WalkGrid | null {
  if (!g?.bits) return null;
  const raw = atob(g.bits);
  const bits = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bits[i] = raw.charCodeAt(i);
  return { u0: g.origin_ue[0], v0: g.origin_ue[1], cell: g.cell_cm, w: g.w, h: g.h, bits };
}

function gridFree(g: WalkGrid, x: number, y: number): boolean {
  const iu = Math.floor((x - g.u0) / g.cell);
  const iv = Math.floor((y - g.v0) / g.cell);
  if (iu < 0 || iv < 0 || iu >= g.w || iv >= g.h) return false;
  const idx = iv * g.w + iu;
  return ((g.bits[idx >> 3] >> (7 - (idx & 7))) & 1) === 1;
}

/** Nearest free grid point (cell centre) within maxCm, or null. */
export function nearestFree(g: WalkGrid, x: number, y: number, maxCm = 250): [number, number] | null {
  const iu0 = Math.floor((x - g.u0) / g.cell);
  const iv0 = Math.floor((y - g.v0) / g.cell);
  const R = Math.ceil(maxCm / g.cell);
  let best: [number, number] | null = null;
  let bestD = Infinity;
  for (let r = 0; r <= R; r++) {
    if (best && r * g.cell > Math.sqrt(bestD)) break;
    for (let dv = -r; dv <= r; dv++) {
      for (let du = -r; du <= r; du++) {
        if (Math.max(Math.abs(du), Math.abs(dv)) !== r) continue;
        const iu = iu0 + du;
        const iv = iv0 + dv;
        if (iu < 0 || iv < 0 || iu >= g.w || iv >= g.h) continue;
        const idx = iv * g.w + iu;
        if (((g.bits[idx >> 3] >> (7 - (idx & 7))) & 1) !== 1) continue;
        const cx = g.u0 + (iu + 0.5) * g.cell;
        const cy = g.v0 + (iv + 0.5) * g.cell;
        const d = (cx - x) ** 2 + (cy - y) ** 2;
        if (d < bestD) {
          bestD = d;
          best = [cx, cy];
        }
      }
    }
  }
  return best;
}

/** Walk area: grid from the geometry (walls, windows, furniture), or the old floor rectangles without it. */
export interface WalkArea {
  rects: WalkRect[];
  grid: WalkGrid | null;
}

export interface WalkState {
  x: number;
  y: number;
  z: number;
  yaw: number; // deg (UE Z-up: 0 = +X, +90 = +Y)
  pitch: number; // deg (+up, -down)
  vx: number;
  vy: number;
  vz: number;
  grounded: boolean;
  landTimer: number;
  hopSpeed: number;
}

export function createWalkState(pose?: WalkPose | null): WalkState {
  return {
    x: pose?.x ?? 0,
    y: pose?.y ?? 0,
    z: pose?.z ?? WALK_CONST.EYE,
    yaw: pose?.yaw ?? 0,
    pitch: pose?.pitch ?? -4,
    vx: 0,
    vy: 0,
    vz: 0,
    grounded: true,
    landTimer: 0,
    hopSpeed: WALK_CONST.WALK,
  };
}

function pointInWalkable(x: number, y: number, rects: WalkRect[]): boolean {
  if (!rects.length) return true;
  const pad = WALK_CONST.DOOR_BRIDGE;
  for (let i = 0; i < rects.length; i++) {
    const [x0, y0, x1, y1] = rects[i];
    if (x >= x0 - pad && x <= x1 + pad && y >= y0 - pad && y <= y1 + pad) {
      return true;
    }
  }
  return false;
}

function canStand(x: number, y: number, area: WalkArea): boolean {
  if (area.grid) return gridFree(area.grid, x, y);
  const rects = area.rects;
  if (!rects.length) return true;
  // Require center plus cardinal reach inside union of room rects
  const r = WALK_CONST.WALL_REACH;
  return (
    pointInWalkable(x, y, rects) &&
    pointInWalkable(x + r, y, rects) &&
    pointInWalkable(x - r, y, rects) &&
    pointInWalkable(x, y + r, rects) &&
    pointInWalkable(x, y - r, rects)
  );
}

/** Smooth wall-sliding resolution: try full move -> X-only -> Y-only -> stay */
export function slideMove(x: number, y: number, nx: number, ny: number, area: WalkArea): [number, number] {
  if (!area.grid && !area.rects.length) return [nx, ny];
  // Starting in a blocked spot (a preset camera next to furniture): the first step moves to the nearest free floor,
  // so you never walk through a table or sofa. Without a grid the old free movement into the area stays.
  if (area.grid && !gridFree(area.grid, x, y)) return nearestFree(area.grid, x, y) ?? [nx, ny];
  if (!area.grid && !pointInWalkable(x, y, area.rects)) return [nx, ny];
  if (canStand(nx, ny, area)) return [nx, ny];
  if (canStand(nx, y, area)) return [nx, y];
  if (canStand(x, ny, area)) return [x, ny];
  return [x, y];
}

export interface WalkKeys {
  forward: boolean;
  back: boolean;
  left: boolean;
  right: boolean;
  sprint: boolean;
  jump: boolean;
  turnLeft: boolean; // arrow keys and on-screen buttons turn like Street View
  turnRight: boolean;
}

export const TURN_SPEED = 75; // deg/s

/** Advance grounded walk physics by dt seconds; returns true if pose changed meaningfully */
export function stepWalk(st: WalkState, keys: WalkKeys, area: WalkArea, dtRaw: number): boolean {
  const dt = Math.min(0.05, Math.max(0.001, dtRaw));
  const turn = (keys.turnRight ? 1 : 0) - (keys.turnLeft ? 1 : 0);
  if (turn) st.yaw = wrapYaw(st.yaw + turn * TURN_SPEED * dt);
  const prevX = st.x;
  const prevY = st.y;
  const prevZ = st.z;

  const fwdInput = (keys.forward ? 1 : 0) - (keys.back ? 1 : 0);
  const sideInput = (keys.right ? 1 : 0) - (keys.left ? 1 : 0);
  const moving = fwdInput !== 0 || sideInput !== 0;

  // UE5 left-handed Z-up horizontal basis:
  // Yaw = 0 -> Forward (+1, 0), Right (0, +1)
  // Yaw = +90 -> Forward (0, +1), Right (-1, 0)
  const rad = (st.yaw * Math.PI) / 180;
  const fx = Math.cos(rad);
  const fy = Math.sin(rad);
  const rx = -fy;
  const ry = fx;

  let wishX = fx * fwdInput + rx * sideInput;
  let wishY = fy * fwdInput + ry * sideInput;
  const len = Math.hypot(wishX, wishY);
  if (len > 1e-4) {
    wishX /= len;
    wishY /= len;
  }

  const baseSpeed = keys.sprint ? WALK_CONST.SPRINT : WALK_CONST.WALK;

  if (st.grounded) {
    if (st.landTimer > 0) st.landTimer = Math.max(0, st.landTimer - dt);

    if (keys.jump) {
      st.vz = WALK_CONST.JUMP_V;
      st.grounded = false;
      if (st.landTimer > 0 && moving) {
        st.hopSpeed = Math.min(WALK_CONST.MAX_HOP, Math.max(baseSpeed, st.hopSpeed * WALK_CONST.HOP_GAIN));
      } else {
        st.hopSpeed = baseSpeed;
      }
    } else if (moving) {
      const targetSpeed = st.landTimer > 0 ? Math.max(baseSpeed, st.hopSpeed) : baseSpeed;
      const accel = Math.min(1, 30 * dt); // full speed after about 0.1 s
      st.vx += (wishX * targetSpeed - st.vx) * accel;
      st.vy += (wishY * targetSpeed - st.vy) * accel;
    } else {
      const drop = Math.max(0, 1 - WALK_CONST.FRICTION * dt);
      st.vx *= drop;
      st.vy *= drop;
      if (Math.hypot(st.vx, st.vy) < 1.5) {
        st.vx = 0;
        st.vy = 0;
        st.hopSpeed = WALK_CONST.WALK;
      }
    }
  } else {
    // Gentle air steer while jumping
    if (moving) {
      st.vx += (wishX * st.hopSpeed - st.vx) * Math.min(1, 3.2 * dt);
      st.vy += (wishY * st.hopSpeed - st.vy) * Math.min(1, 3.2 * dt);
    }
    st.vz -= WALK_CONST.GRAVITY * dt;
    st.z += st.vz * dt;
    if (st.z <= WALK_CONST.EYE) {
      st.z = WALK_CONST.EYE;
      st.vz = 0;
      st.grounded = true;
      st.landTimer = WALK_CONST.HOP_WINDOW;
    }
  }

  if (Math.abs(st.vx) > 0.05 || Math.abs(st.vy) > 0.05) {
    const [nx, ny] = slideMove(st.x, st.y, st.x + st.vx * dt, st.y + st.vy * dt, area);
    if (Math.abs(nx - st.x) < 1e-4) st.vx = 0;
    if (Math.abs(ny - st.y) < 1e-4) st.vy = 0;
    st.x = nx;
    st.y = ny;
  }

  return turn !== 0 || Math.abs(st.x - prevX) > 0.04 || Math.abs(st.y - prevY) > 0.04 || Math.abs(st.z - prevZ) > 0.04;
}

export function clampPitch(pitch: number): number {
  return Math.max(-WALK_CONST.PITCH_MAX, Math.min(WALK_CONST.PITCH_MAX, pitch));
}

export function wrapYaw(yaw: number): number {
  return ((yaw % 360) + 360) % 360;
}

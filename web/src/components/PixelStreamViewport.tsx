import { useEffect, useMemo, useRef, useState } from "react";
import { Config, PixelStreaming } from "@epicgames-ps/lib-pixelstreamingfrontend-ue5.7";
import {
  WALK_CONST,
  clampPitch,
  createWalkState,
  decodeWalkGrid,
  stepWalk,
  wrapYaw,
  type WalkArea,
  type WalkGridData,
  type WalkKeys,
  type WalkRect,
  type WalkState,
} from "../walk/walkPhysics";
import type { WalkPose } from "../types";

export interface StreamTelemetry {
  status: "connecting" | "streaming" | "disconnected";
  fps: number;
  bitrateKbps: number;
  width: number;
  height: number;
}

export type ViewMode = "walk" | "plan3d" | "sketch";

export type VirtualKey = "forward" | "back" | "left" | "right" | "turnLeft" | "turnRight";

/** External control of the viewer (on-screen buttons, sketch). */
export interface ViewportControl {
  setKey: (k: VirtualKey, down: boolean) => void;
  getPose: () => WalkPose;
}

interface Props {
  signallingUrl: string;
  mode?: ViewMode;
  controlRef?: React.MutableRefObject<ViewportControl | null>;
  onInteract?: (kind: "look" | "move") => void;
  interactive: boolean;
  walkRects: WalkRect[];
  walkGrid?: WalkGridData | null;
  syncedPose: WalkPose | null;
  syncedPoseNonce: number;
  onTelemetry?: (t: StreamTelemetry) => void;
  onPoseSend?: (pose: WalkPose) => void;
  onZoomChange?: (active: boolean) => void;
  onPointerLockChange?: (locked: boolean) => void;
  fallbackImageUrl?: string;
}

export function PixelStreamViewport({
  signallingUrl,
  interactive,
  walkRects,
  walkGrid,
  mode = "walk",
  controlRef,
  onInteract,
  syncedPose,
  syncedPoseNonce,
  onTelemetry,
  onPoseSend,
  onZoomChange,
  onPointerLockChange,
  fallbackImageUrl,
}: Props) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const hostRef = useRef<HTMLDivElement | null>(null);
  const psRef = useRef<PixelStreaming | null>(null);
  const [status, setStatus] = useState<StreamTelemetry["status"]>("connecting");
  const [fpv, setFpv] = useState(false);
  useEffect(() => {
    const on = () => setFpv(document.pointerLockElement === containerRef.current);
    document.addEventListener("pointerlockchange", on);
    return () => document.removeEventListener("pointerlockchange", on);
  }, []);

  // Grounded walk physics state
  const walkRef = useRef<WalkState>(createWalkState(syncedPose));
  const keysRef = useRef<WalkKeys>({
    forward: false,
    back: false,
    left: false,
    right: false,
    sprint: false,
    jump: false,
    turnLeft: false,
    turnRight: false,
  });
  const lookDirtyRef = useRef(false);
  const draggingRef = useRef(false);
  const dragMovedRef = useRef(false);
  const lastMouseRef = useRef({ x: 0, y: 0 });
  const interactiveRef = useRef(interactive);
  const grid = useMemo(() => decodeWalkGrid(walkGrid), [walkGrid]);
  const areaRef = useRef<WalkArea>({ rects: walkRects, grid });
  const onPoseSendRef = useRef(onPoseSend);
  const modeRef = useRef<ViewMode>(mode);
  const onInteractRef = useRef(onInteract);
  // Top-down model: orbit around the apartment centre (UE 0,0); dragging rotates, wheel and buttons zoom
  const orbitRef = useRef({ yaw: 225, pitch: -58, dist: 1650 });
  const orbitDirtyRef = useRef(false);

  modeRef.current = mode;
  onInteractRef.current = onInteract;
  interactiveRef.current = interactive;
  areaRef.current = { rects: walkRects, grid };
  onPoseSendRef.current = onPoseSend;

  // Sync pose whenever user teleports, switches apartment, or initializes walk camera
  useEffect(() => {
    if (!syncedPose) return;
    walkRef.current = createWalkState(syncedPose);
    lookDirtyRef.current = true;
  }, [syncedPose, syncedPoseNonce]);

  // On view change: the walk returns to the last pose, the model puts the camera above the apartment
  useEffect(() => {
    if (mode === "walk") lookDirtyRef.current = true;
    if (mode === "plan3d") orbitDirtyRef.current = true;
    if (mode !== "walk" && document.pointerLockElement) document.exitPointerLock?.();
  }, [mode]);

  useEffect(() => {
    if (!controlRef) return;
    controlRef.current = {
      setKey: (k, down) => {
        keysRef.current[k] = down;
        if (down && modeRef.current === "walk") onInteractRef.current?.(k === "turnLeft" || k === "turnRight" ? "look" : "move");
      },
      getPose: () => {
        const st = walkRef.current;
        return { x: st.x, y: st.y, z: st.z, pitch: st.pitch, yaw: st.yaw };
      },
    };
  }, [controlRef]);

  // Pure WebRTC 1080p60 video connection (KeyboardInput/MouseInput disabled so UE DefaultPawn NEVER flies!)
  useEffect(() => {
    const el = hostRef.current;
    if (!el || !signallingUrl) return;

    const config = new Config({
      useUrlParams: false,
      initialSettings: {
        ss: signallingUrl,
        AutoConnect: true,
        AutoPlayVideo: true,
        StartVideoMuted: true,
        HoveringMouse: true,
        KeyboardInput: false,
        MouseInput: false,
        TouchInput: false,
        MatchViewportRes: false,
        WaitForStreamer: true,
        TimeoutIfIdle: false,
        SuppressBrowserKeys: false,
        ControlsQuality: true,
      },
    });

    const ps = new PixelStreaming(config, { videoElementParent: el });
    psRef.current = ps;

    const onVideoInit = () => {
      setStatus("streaming");
      onTelemetry?.({ status: "streaming", fps: 60, bitrateKbps: 0, width: 1920, height: 1080 });
    };

    const onDisconnected = () => {
      setStatus("disconnected");
      onTelemetry?.({ status: "disconnected", fps: 0, bitrateKbps: 0, width: 0, height: 0 });
    };

    const onStats = (ev: Event) => {
      const detail = (ev as CustomEvent)?.detail;
      const v = detail?.aggregatedStats?.inboundVideoStats;
      if (!v) return;
      onTelemetry?.({
        status: "streaming",
        fps: Math.round(v.framesPerSecond || 0),
        bitrateKbps: Math.round((v.bitrate || 0) / 1000),
        width: v.frameWidth || 1920,
        height: v.frameHeight || 1080,
      });
    };

    ps.addEventListener("videoInitialized", onVideoInit);
    ps.addEventListener("webRtcDisconnected", onDisconnected);
    ps.addEventListener("statsReceived", onStats);

    return () => {
      try {
        ps.disconnect();
      } catch {
        // ignore cleanup race
      }
      psRef.current = null;
      el.innerHTML = "";
    };
  }, [signallingUrl]);

  // Grounded WASD / Arrows / Shift / Space + PointerLock / Drag / Two-Finger Wheel Look Loop
  useEffect(() => {
    const isTypingTarget = (t: EventTarget | null) =>
      t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement || t instanceof HTMLSelectElement;

    const setKey = (code: string, down: boolean) => {
      const k = keysRef.current;
      if (code === "KeyW" || code === "ArrowUp") k.forward = down;
      if (code === "KeyS" || code === "ArrowDown") k.back = down;
      if (code === "KeyA") k.left = down;
      if (code === "KeyD") k.right = down;
      if (code === "ArrowLeft") k.turnLeft = down;
      if (code === "ArrowRight") k.turnRight = down;
      if (code === "ShiftLeft" || code === "ShiftRight") k.sprint = down;
      if (code === "Space") k.jump = down;
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (!interactiveRef.current || isTypingTarget(e.target)) return;
      if (["Space", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(e.code)) {
        e.preventDefault();
      }
      setKey(e.code, true);
      if (["KeyW", "KeyS", "KeyA", "KeyD", "ArrowUp", "ArrowDown"].includes(e.code)) onInteractRef.current?.("move");
      if (["ArrowLeft", "ArrowRight"].includes(e.code)) onInteractRef.current?.("look");
    };

    const onKeyUp = (e: KeyboardEvent) => {
      setKey(e.code, false);
    };

    const onBlur = () => {
      keysRef.current = { forward: false, back: false, left: false, right: false, sprint: false, jump: false, turnLeft: false, turnRight: false };
      draggingRef.current = false;
    };

    const onMouseMove = (e: MouseEvent) => {
      if (!interactiveRef.current) return;
      const locked = document.pointerLockElement === containerRef.current;
      if (modeRef.current === "plan3d") {
        if (!draggingRef.current) return;
        const dx = e.clientX - lastMouseRef.current.x;
        const dy = e.clientY - lastMouseRef.current.y;
        lastMouseRef.current = { x: e.clientX, y: e.clientY };
        const o = orbitRef.current;
        o.yaw = wrapYaw(o.yaw - dx * 0.25);
        o.pitch = Math.max(-85, Math.min(-25, o.pitch + dy * 0.2));
        orbitDirtyRef.current = true;
        return;
      }
      if (locked) {
        onInteractRef.current?.("look");
        walkRef.current.yaw = wrapYaw(walkRef.current.yaw + e.movementX * WALK_CONST.SENS_LOCK);
        walkRef.current.pitch = clampPitch(walkRef.current.pitch - e.movementY * WALK_CONST.SENS_LOCK);
        lookDirtyRef.current = true;
      } else if (draggingRef.current) {
        const dx = e.clientX - lastMouseRef.current.x;
        const dy = e.clientY - lastMouseRef.current.y;
        lastMouseRef.current = { x: e.clientX, y: e.clientY };
        if (Math.abs(dx) + Math.abs(dy) > 2) {
          dragMovedRef.current = true;
          onInteractRef.current?.("look");
        }
        walkRef.current.yaw = wrapYaw(walkRef.current.yaw - dx * WALK_CONST.SENS_DRAG);
        walkRef.current.pitch = clampPitch(walkRef.current.pitch + dy * WALK_CONST.SENS_DRAG);
        lookDirtyRef.current = true;
      }
    };

    const onMouseUpGlobal = (e: MouseEvent) => {
      if (e.button === 0) draggingRef.current = false;
      if (e.button === 2) onZoomChange?.(false);
    };

    const onPointerLock = () => {
      onPointerLockChange?.(document.pointerLockElement === containerRef.current);
    };

    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    window.addEventListener("blur", onBlur);
    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", onMouseUpGlobal);
    document.addEventListener("pointerlockchange", onPointerLock);

    // Physics every frame, pose to UE every frame too (at most about 60 times a second, matching the 60 fps stream)
    let rafId = 0;
    let lastTime = performance.now();
    let lastSentTime = 0;

    const tick = (now: number) => {
      rafId = requestAnimationFrame(tick);
      const dt = (now - lastTime) / 1000;
      lastTime = now;
      if (!interactiveRef.current) return;

      if (modeRef.current === "plan3d") {
        const k = keysRef.current;
        const o = orbitRef.current;
        const turn = (k.turnRight || k.right ? 1 : 0) - (k.turnLeft || k.left ? 1 : 0);
        const zoom = (k.back ? 1 : 0) - (k.forward ? 1 : 0);
        if (turn) { o.yaw = wrapYaw(o.yaw + turn * 60 * dt); orbitDirtyRef.current = true; }
        if (zoom) { o.dist = Math.max(900, Math.min(2600, o.dist + zoom * 900 * dt)); orbitDirtyRef.current = true; }
        if (orbitDirtyRef.current && now - lastSentTime >= 14) {
          orbitDirtyRef.current = false;
          lastSentTime = now;
          const yr = (o.yaw * Math.PI) / 180;
          const pr = (o.pitch * Math.PI) / 180;
          const fx = Math.cos(pr) * Math.cos(yr);
          const fy = Math.cos(pr) * Math.sin(yr);
          const fz = Math.sin(pr);
          onPoseSendRef.current?.({
            x: Number((-fx * o.dist).toFixed(1)),
            y: Number((-fy * o.dist).toFixed(1)),
            z: Number((60 - fz * o.dist).toFixed(1)),
            pitch: Number(o.pitch.toFixed(2)),
            yaw: Number(o.yaw.toFixed(2)),
          });
        }
        return;
      }
      if (modeRef.current !== "walk") return;

      const moved = stepWalk(walkRef.current, keysRef.current, areaRef.current, dt);
      if ((moved || lookDirtyRef.current) && now - lastSentTime >= 14) {
        lookDirtyRef.current = false;
        lastSentTime = now;
        const st = walkRef.current;
        onPoseSendRef.current?.({
          x: Number(st.x.toFixed(1)),
          y: Number(st.y.toFixed(1)),
          z: Number(st.z.toFixed(1)),
          pitch: Number(st.pitch.toFixed(2)),
          yaw: Number(st.yaw.toFixed(2)),
        });
      }
    };
    rafId = requestAnimationFrame(tick);

    return () => {
      cancelAnimationFrame(rafId);
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
      window.removeEventListener("blur", onBlur);
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", onMouseUpGlobal);
      document.removeEventListener("pointerlockchange", onPointerLock);
    };
  }, [onPointerLockChange, onZoomChange]);

  const handleMouseDown = (e: React.MouseEvent) => {
    if (!interactive) return;
    if (e.button === 2) {
      e.preventDefault();
      onZoomChange?.(true);
      return;
    }
    if (e.button === 0 && document.pointerLockElement !== containerRef.current) {
      draggingRef.current = true;
      dragMovedRef.current = false;
      lastMouseRef.current = { x: e.clientX, y: e.clientY };
    }
  };

  // Two-finger trackpad scroll look
  const handleWheel = (e: React.WheelEvent) => {
    if (!interactive || e.ctrlKey) return;
    e.preventDefault();
    if (modeRef.current === "plan3d") {
      const o = orbitRef.current;
      o.dist = Math.max(900, Math.min(2600, o.dist + e.deltaY * 2));
      orbitDirtyRef.current = true;
      return;
    }
    onInteractRef.current?.("look");
    walkRef.current.yaw = wrapYaw(walkRef.current.yaw + e.deltaX * WALK_CONST.SENS_WHEEL);
    walkRef.current.pitch = clampPitch(walkRef.current.pitch - e.deltaY * WALK_CONST.SENS_WHEEL * 0.85);
    lookDirtyRef.current = true;
  };

  return (
    <div
      ref={containerRef}
      className={`fixed inset-0 z-0 bg-[var(--bg)] ${interactive ? "cursor-grab active:cursor-grabbing" : ""}`}
      onMouseDown={handleMouseDown}
      onMouseUp={(e) => {
        // a single click without dragging: FPS mode (the mouse alone turns the view), Esc exits
        if (e.button === 0 && interactive && modeRef.current === "walk" && !dragMovedRef.current && document.pointerLockElement !== containerRef.current) {
          containerRef.current?.requestPointerLock?.();
        }
      }}
      onWheel={handleWheel}
      onContextMenu={(e) => e.preventDefault()}
    >
      {fallbackImageUrl && status !== "streaming" && (
        <img
          src={fallbackImageUrl}
          alt="Apartment preview"
          className="absolute inset-0 w-full h-full object-cover opacity-85 transition-opacity duration-700 pointer-events-none"
        />
      )}
      {status !== "streaming" && <span className="arch-loading" role="status" aria-label="Loading apartment" />}
      {fpv && <span className="arch-fpv-hint">Press Esc to get the cursor back</span>}
      <div
        ref={hostRef}
        className={`ps-video-host pointer-events-none transition-opacity duration-700 ${
          status === "streaming" ? "opacity-100" : "opacity-0"
        }`}
      />
    </div>
  );
}

import { useCallback, useEffect, useRef, useState } from "react";
import { Camera, Images, Paintbrush, Play, Sun } from "lucide-react";
import { PixelStreamViewport, type StreamTelemetry, type ViewMode, type ViewportControl } from "./components/PixelStreamViewport";
import { ModeSwitch, MoveKeys } from "./components/ViewerControls";
import { PlanSketch, type SketchData } from "./components/PlanSketch";
import { Dashboard } from "./components/Dashboard";
import { decodeWalkGrid, nearestFree } from "./walk/walkPhysics";
import { GalleryLightbox } from "./components/GalleryLightbox";
import { TourPlaybackBar } from "./components/TourPlaybackBar";
import type { AppConfig, TourState, WalkPose } from "./types";

type DockPanel = "finishes" | "light" | "views" | null;

function formatHour(h: number): string {
  const hrs = Math.floor(h);
  const mins = Math.round((h - hrs) * 60) % 60;
  return `${String(hrs).padStart(2, "0")}:${String(mins).padStart(2, "0")}`;
}

function phaseLabel(h: number): string {
  if (h >= 20 || h < 5.75) return "Night";
  if (h >= 17.25) return "Golden hour";
  if (h < 7.75) return "Dawn";
  return "Daylight";
}

async function postJson(path: string, body: unknown) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return res.json();
}

export default function App() {
  if (typeof location !== "undefined" && location.pathname.startsWith("/panel")) return <Dashboard />;
  return <Viewer />;
}

function Viewer() {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [activePanel, setActivePanel] = useState<DockPanel>(null);
  const [galleryOpen, setGalleryOpen] = useState(false);

  const [telemetry, setTelemetry] = useState<StreamTelemetry>({
    status: "connecting",
    fps: 0,
    bitrateKbps: 0,
    width: 1920,
    height: 1080,
  });

  // Live architectural state
  const [floorId, setFloorId] = useState("oak_natural");
  const [wallId, setWallId] = useState("archviz_white");
  const [hour, setHour] = useState(15.0);
  const [lights, setLights] = useState({ ceiling: true, kitchen: true, accent: true });
  const [tour, setTour] = useState<TourState>({
    active: false,
    paused: false,
    speed: 1,
    progress: 0,
    shotIndex: 0,
    shotLabel: "",
  });

  // Grounded walk synced pose (set on initial boot, teleport, and apartment switch)
  const [syncedPose, setSyncedPose] = useState<WalkPose | null>(null);
  const [syncedPoseNonce, setSyncedPoseNonce] = useState(0);

  const timeDebounceRef = useRef<number | null>(null);

  const applyConfigState = useCallback((d: AppConfig) => {
    setConfig(d);
    setFloorId(d.state.floorId);
    setWallId(d.state.wallId);
    setHour(d.state.hour ?? 15.0);
    setLights(d.state.lights);
    setTour(d.state.tour);
  }, []);

  const refreshConfig = useCallback(async () => {
    try {
      const r = await fetch("/api/config");
      const d: AppConfig = await r.json();
      applyConfigState(d);
      return d;
    } catch {
      return null;
    }
  }, [applyConfigState]);

  // Initial bootstrap + activate ArchvizCineCam for grounded walking
  useEffect(() => {
    refreshConfig().then(async (d0) => {
      let d = d0;
      if (!d?.rcConnected) return;
      // /?apt=<id>: viewer for one apartment (embed code from the panel and from MCP)
      const want = new URLSearchParams(location.search).get("apt");
      if (want && want !== d.aptId && d.apartments.some((a) => a.id === want)) {
        const sw = await postJson("/api/apartments/switch", { aptId: want }).catch(() => null);
        if (sw?.ok) d = (await refreshConfig()) ?? d;
      }
      const act = await postJson("/api/walk/activate", {}).catch(() => null);
      if (act?.ok && act.pose) {
        setSyncedPose(act.pose);
        setSyncedPoseNonce((n) => n + 1);
      }
    });
  }, [refreshConfig]);

  // Poll tour progress only when tour is running
  useEffect(() => {
    if (!tour.active) return;
    const id = window.setInterval(async () => {
      try {
        const r = await fetch("/api/compass");
        const d = await r.json();
        if (d.tour) setTour(d.tour);
      } catch {
        // ignore
      }
    }, 350);
    return () => clearInterval(id);
  }, [tour.active]);

  // Keyboard shortcuts (F finishes, L light, C views, Esc closes)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement) return;
      if (e.key === "Escape") {
        setActivePanel(null);
        setGalleryOpen(false);
        return;
      }
      const k = e.key.toLowerCase();
      if (k === "f") setActivePanel((p) => (p === "finishes" ? null : "finishes"));
      if (k === "l") setActivePanel((p) => (p === "light" ? null : "light"));
      if (k === "c") setActivePanel((p) => (p === "views" ? null : "views"));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Handlers
  // Camera pose: a persistent WebSocket to the proxy (/api/pose-ws), which forwards poses in order to UE over a persistent
  // Remote Control WebSocket. Without the channel (e.g. while the proxy restarts) each pose goes as a plain POST.
  const rcWsRef = useRef<WebSocket | null>(null);
  const poseWsUrl = config ? `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/pose-ws` : null;
  useEffect(() => {
    if (!poseWsUrl) return;
    let closed = false;
    let retry = 0;
    const open = () => {
      if (closed) return;
      const ws = new WebSocket(poseWsUrl);
      rcWsRef.current = ws;
      ws.onclose = () => {
        if (rcWsRef.current === ws) rcWsRef.current = null;
        if (!closed) retry = window.setTimeout(open, 2000);
      };
      ws.onerror = () => ws.close();
      ws.onmessage = () => {};
    };
    open();
    return () => {
      closed = true;
      window.clearTimeout(retry);
      rcWsRef.current?.close();
      rcWsRef.current = null;
    };
  }, [poseWsUrl]);

  const handlePoseSend = useCallback(
    (pose: WalkPose) => {
      const ws = rcWsRef.current;
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify(pose));
        return;
      }
      fetch("/api/walk/pose", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(pose),
        keepalive: true,
      }).catch(() => {});
    },
    []
  );

  // Viewer modes: walk, top-down model (no ceiling), 2D sketch
  const [viewMode, setViewMode] = useState<ViewMode>("walk");
  const controlRef = useRef<ViewportControl | null>(null);
  const [sketchPose, setSketchPose] = useState<WalkPose | null>(null);
  const lastUeModeRef = useRef<"walk" | "plan3d">("walk");
  const changeMode = useCallback((m: ViewMode) => {
    setActivePanel(null);
    if (m === "sketch") setSketchPose(controlRef.current?.getPose() ?? null);
    const ue = m === "plan3d" ? "plan3d" : "walk";
    if (ue !== lastUeModeRef.current) {
      lastUeModeRef.current = ue;
      postJson("/api/view-mode", { mode: ue }).catch(() => {});
    }
    setViewMode(m);
  }, []);
  const handlePickRoom = useCallback(
    (room: SketchData["rooms"][number]) => {
      const sk = config?.sketch as SketchData | undefined;
      if (!sk) return;
      const [W, H] = sk.size_m;
      let x = 100 * (room.centroid[0] - W / 2);
      let y = 100 * (room.centroid[1] - H / 2);
      const grid = decodeWalkGrid(config?.actors?.walk_grid);
      const snap = grid ? nearestFree(grid, x, y, 400) : null;
      if (snap) [x, y] = snap;
      const bx = 100 * ((room.bbox[0] + room.bbox[2]) / 2 - W / 2);
      const by = 100 * ((room.bbox[1] + room.bbox[3]) / 2 - H / 2);
      const far = Math.hypot(bx - x, by - y) > 60;
      const yaw = far ? (Math.atan2(by - y, bx - x) * 180) / Math.PI : controlRef.current?.getPose().yaw ?? 0;
      setSyncedPose({ x, y, z: 165, pitch: -4, yaw });
      setSyncedPoseNonce((n) => n + 1);
      changeMode("walk");
    },
    [config, changeMode]
  );

  const handleZoomChange = useCallback((active: boolean) => {
    postJson("/api/zoom", { active }).catch(() => {});
  }, []);

  const handleFloor = (id: string) => {
    setFloorId(id);
    postJson("/api/floor", { id }).catch(() => {});
  };

  const handleWall = (id: string) => {
    setWallId(id);
    postJson("/api/wall", { id }).catch(() => {});
  };

  const handleHourChange = (nextHour: number) => {
    setHour(nextHour);
    if (timeDebounceRef.current) window.clearTimeout(timeDebounceRef.current);
    timeDebounceRef.current = window.setTimeout(async () => {
      const res = await postJson("/api/time", { hour: nextHour }).catch(() => null);
      if (res?.lights) setLights(res.lights);
    }, 35);
  };

  const handleToggleLight = (group: "ceiling" | "kitchen" | "accent") => {
    const next = !lights[group];
    setLights((prev) => ({ ...prev, [group]: next }));
    postJson("/api/lights", { group, on: next }).catch(() => {});
  };

  const handleTeleport = async (cameraIndex: number) => {
    const res = await postJson("/api/camera/teleport", { cameraIndex }).catch(() => null);
    if (res?.ok && res.pose) {
      setSyncedPose(res.pose);
      setSyncedPoseNonce((n) => n + 1);
    }
    setTour((t) => ({ ...t, active: false }));
  };

  const handleToggleTour = async () => {
    if (tour.active) {
      const res = await postJson("/api/tour", { mode: "stop" }).catch(() => null);
      if (res?.tour) setTour(res.tour);
      else setTour((t) => ({ ...t, active: false }));
    } else {
      setActivePanel(null);
      const res = await postJson("/api/tour", { mode: "start" }).catch(() => null);
      if (res?.tour) setTour(res.tour);
    }
  };

  const interactiveWalk = !galleryOpen && !tour.active;
  const floorPresets = config?.actors?.floor_presets || [];
  const wallPresets = config?.actors?.wall_presets || [];
  const cameras = config?.actors?.cameras || [];
  const walkRects = config?.actors?.walk_rects_ue || [];
  const fallbackImg = config?.gallery?.[0]?.url;

  return (
    <div className="relative w-screen h-screen overflow-hidden bg-[var(--bg)]">
      {/* Full-bleed 1080p60 UE 5.8 Lumen HWRT Pixel Streaming Viewport with grounded walk */}
      {config && (
        <PixelStreamViewport
          signallingUrl={config.signallingUrl}
          interactive={interactiveWalk && viewMode !== "sketch"}
          walkRects={walkRects}
          walkGrid={config?.actors?.walk_grid}
          mode={viewMode}
          controlRef={controlRef}
          syncedPose={syncedPose}
          syncedPoseNonce={syncedPoseNonce}
          onTelemetry={setTelemetry}
          onPoseSend={handlePoseSend}
          onZoomChange={handleZoomChange}
          fallbackImageUrl={fallbackImg}
        />
      )}

      {/* View: Walk · 3D plan · Sketch */}
      <div className="fixed top-4 left-1/2 -translate-x-1/2 z-30">
        <ModeSwitch mode={viewMode} onChange={changeMode} />
      </div>
      {telemetry.status === "streaming" && !tour.active && <MoveKeys mode={viewMode} control={controlRef} panelOpen={activePanel !== null} />}
      <PlanSketch open={viewMode === "sketch"} sketch={config?.sketch as SketchData | undefined} pose={sketchPose} onPickRoom={handlePickRoom} onClose={() => changeMode("walk")} />

      {/* Tour Playback Bar (visible ONLY during Cinematic Tour) */}
      <TourPlaybackBar
        tour={tour}
        onTogglePause={() => {
          const mode = tour.paused ? "resume" : "pause";
          setTour((t) => ({ ...t, paused: !t.paused }));
          postJson("/api/tour", { mode }).catch(() => {});
        }}
        onSpeedChange={(speed) => {
          setTour((t) => ({ ...t, speed }));
          postJson("/api/tour", { mode: "speed", speed }).catch(() => {});
        }}
        onSeek={(progress) => {
          setTour((t) => ({ ...t, progress }));
          postJson("/api/tour", { mode: "seek", progress }).catch(() => {});
        }}
        onReplay={() => postJson("/api/tour", { mode: "replay" }).catch(() => {})}
        onStop={handleToggleTour}
      />

      {/* Compact Popover Above Bottom Dock (ONLY one active at a time) */}
      {activePanel && (
        <div className="fixed bottom-[76px] left-1/2 -translate-x-1/2 z-30 arch-panel rounded-2xl p-4 w-[min(440px,92vw)]">
          {/* 1. FINISHES (Floor & Wall Swatches) */}
          {activePanel === "finishes" && (
            <div className="space-y-4">
              <div>
                <div className="flex items-center justify-between mb-2">
                  <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--ink-muted)]">
                    Flooring
                  </span>
                  <span className="text-[12px] text-[var(--ink)]">
                    {floorPresets.find((f) => f.id === floorId)?.label}
                  </span>
                </div>
                <div className="grid grid-cols-5 gap-2">
                  {floorPresets.map((fp) => {
                    const active = fp.id === floorId;
                    return (
                      <button
                        key={fp.id}
                        onClick={() => handleFloor(fp.id)}
                        className="group flex flex-col items-center gap-1.5 cursor-pointer"
                        title={fp.label}
                      >
                        <span
                          className={`w-full h-9 rounded-lg border transition-all ${
                            active
                              ? "border-[var(--accent)] ring-2 ring-[var(--accent)]/40"
                              : "border-[var(--border-strong)] group-hover:border-[var(--ink-muted)]"
                          }`}
                          style={{ backgroundColor: fp.swatch }}
                        />
                        <span className={`text-[10px] truncate max-w-full ${active ? "text-[var(--ink)] font-medium" : "text-[var(--ink-muted)]"}`}>
                          {fp.label.split(" ")[0]}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="pt-3 border-t border-[var(--border)]">
                <div className="flex items-center justify-between mb-2">
                  <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--ink-muted)]">
                    Wall paint
                  </span>
                  <span className="text-[12px] text-[var(--ink)]">
                    {wallPresets.find((w) => w.id === wallId)?.label}
                  </span>
                </div>
                <div className="grid grid-cols-6 gap-2">
                  {wallPresets.map((wp) => {
                    const active = wp.id === wallId;
                    return (
                      <button
                        key={wp.id}
                        onClick={() => handleWall(wp.id)}
                        className="group flex flex-col items-center gap-1.5 cursor-pointer"
                        title={wp.label}
                      >
                        <span
                          className={`w-full h-8 rounded-lg border transition-all ${
                            active
                              ? "border-[var(--accent)] ring-2 ring-[var(--accent)]/40"
                              : "border-[var(--border-strong)] group-hover:border-[var(--ink-muted)]"
                          }`}
                          style={{ backgroundColor: wp.swatch }}
                        />
                        <span className={`text-[10px] truncate max-w-full ${active ? "text-[var(--ink)] font-medium" : "text-[var(--ink-muted)]"}`}>
                          {wp.label.split(" ")[0]}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>
          )}

          {/* 2. LIGHT (Warsaw Time of Day + Interior Practicals) */}
          {activePanel === "light" && (
            <div className="space-y-4">
              <div>
                <div className="flex items-center justify-between mb-2.5">
                  <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--ink-muted)]">
                    Warsaw daylight
                  </span>
                  <span className="text-[12px] text-[var(--ink)] tabular font-medium">
                    {formatHour(hour)} · {phaseLabel(hour)}
                  </span>
                </div>
                <input
                  type="range"
                  min={6}
                  max={22.5}
                  step={0.25}
                  value={hour}
                  onChange={(e) => handleHourChange(Number(e.target.value))}
                  className="arch-range"
                />
                <div className="grid grid-cols-4 gap-1.5 mt-3">
                  {[
                    { label: "Morning", h: 8.5 },
                    { label: "Midday", h: 14.5 },
                    { label: "Golden", h: 18.25 },
                    { label: "Night", h: 21.5 },
                  ].map((p) => (
                    <button
                      key={p.label}
                      onClick={() => handleHourChange(p.h)}
                      className={`py-1.5 rounded-lg border text-[11px] font-medium transition-colors cursor-pointer ${
                        Math.abs(hour - p.h) < 1.2
                          ? "border-[var(--accent)] bg-[var(--accent-dim)] text-[var(--ink)]"
                          : "border-[var(--border)] text-[var(--ink-muted)] hover:text-[var(--ink)]"
                      }`}
                    >
                      {p.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="pt-3 border-t border-[var(--border)] flex items-center justify-between gap-2">
                <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--ink-muted)]">
                  Fixtures
                </span>
                <div className="flex items-center gap-1.5">
                  {(
                    [
                      ["ceiling", "Ceiling"],
                      ["kitchen", "Kitchen"],
                      ["accent", "Lamps"],
                    ] as const
                  ).map(([grp, lbl]) => (
                    <button
                      key={grp}
                      onClick={() => handleToggleLight(grp)}
                      className={`px-2.5 py-1 rounded-md border text-[11px] font-medium transition-colors cursor-pointer ${
                        lights[grp]
                          ? "border-[var(--accent)] bg-[var(--accent-dim)] text-[var(--ink)]"
                          : "border-[var(--border)] text-[var(--ink-muted)]"
                      }`}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* 3. VIEWS & TOUR */}
          {activePanel === "views" && (
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--ink-muted)]">
                  Viewpoints
                </span>
                <div className="flex items-center gap-1.5">
                  <button
                    onClick={handleToggleTour}
                    className="px-2.5 py-1 rounded-md border border-[var(--border-strong)] text-[11px] font-medium text-[var(--ink)] hover:bg-[var(--surface-hover)] flex items-center gap-1 cursor-pointer"
                  >
                    <Play className="w-3 h-3" />
                    {tour.active ? "Stop tour" : "Tour"}
                  </button>
                  {config && config.gallery.length > 0 && (
                    <button
                      onClick={() => {
                        setActivePanel(null);
                        setGalleryOpen(true);
                      }}
                      className="px-2.5 py-1 rounded-md border border-[var(--border)] text-[11px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] flex items-center gap-1 cursor-pointer"
                    >
                      <Images className="w-3 h-3" />
                      Stills
                    </button>
                  )}
                </div>
              </div>

              <div className="grid grid-cols-3 gap-1.5">
                {cameras.slice(0, 9).map((c, idx) => (
                  <button
                    key={c.name}
                    onClick={() => handleTeleport(idx)}
                    className="px-2.5 py-2 rounded-lg border border-[var(--border)] hover:border-[var(--border-strong)] hover:bg-[var(--surface-hover)] text-[11px] font-medium text-[var(--ink)] truncate text-left transition-colors cursor-pointer"
                  >
                    {c.label.replace(/^Hero |^Match /i, "")}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Bottom centre: dock with three panels */}
      <nav className="fixed bottom-4 left-1/2 -translate-x-1/2 z-30 flex flex-col items-center gap-2">
        <div className="arch-panel rounded-full p-1 flex items-center gap-0.5">
          {(
            [
              { id: "finishes", label: "Finishes", icon: Paintbrush },
              { id: "light", label: "Light", icon: Sun },
              { id: "views", label: "Views", icon: Camera },
            ] as const
          ).map(({ id, label, icon: Icon }) => {
            const active = activePanel === id;
            return (
              <button
                key={id}
                onClick={() => setActivePanel((p) => (p === id ? null : id))}
                className={`px-3.5 py-2 rounded-full text-[12px] font-medium flex items-center gap-1.5 transition-colors cursor-pointer ${
                  active
                    ? "bg-[var(--ink)] text-[var(--bg)]"
                    : "text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]"
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                {label}
              </button>
            );
          })}
        </div>

      </nav>

      {/* Still Gallery Lightbox */}
      <GalleryLightbox
        open={galleryOpen}
        items={config?.gallery || []}
        onClose={() => setGalleryOpen(false)}
      />
    </div>
  );
}

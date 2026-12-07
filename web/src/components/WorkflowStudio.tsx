import { useEffect, useRef, useState } from "react";
import { Check, Circle, Compass, FileUp, Loader2, Play, Sparkles, X, AlertCircle } from "lucide-react";
import type { ApartmentSummary, VisibleLandmark, WorkflowRunState } from "../types";

interface Props {
  open: boolean;
  onClose: () => void;
  apartments: ApartmentSummary[];
  activeAptId: string;
  onSelectApartment: (aptId: string) => void;
  onApartmentsRefresh: () => void;
}

const MOODS = [
  { id: "milanese", label: "Milanese", desc: "Travertine, taupe plaster, terracotta" },
  { id: "kora_soft_loft", label: "Kora Soft Loft", desc: "Natural oak, soft plaster, bouclé" },
  { id: "warm_walnut_boucle", label: "Warm Walnut", desc: "Walnut parquet, travertine, linen" },
  { id: "dark_editorial", label: "Dark Editorial", desc: "Smoked walnut, warm bronze, slate" },
] as const;

const BUILDINGS = [
  { id: "sample-building", label: "Sample building · Wola" },
  { id: "sample-tower", label: "Sample tower · Mokotów" },
  { id: "mokotow-park", label: "Mokotów Residence · Łazienki" },
  { id: "zlota-44", label: "Złota 44 · Śródmieście" },
] as const;

const SAMPLE_PLANS = [
  { apt: "loft", label: "Sample loft (73.4 m²)", building: "sample-building", floor: 3, azimuth: 95, mood: "milanese" },
  { apt: "a27", label: "Sample apartment A (59.7 m²)", building: "sample-tower", floor: 7, azimuth: 350, mood: "kora_soft_loft" },
  { apt: "a210", label: "Sample apartment B (61.0 m²)", building: "mokotow-park", floor: 4, azimuth: 340, mood: "warm_walnut_boucle" },
] as const;

const DEFAULT_STAGES: WorkflowRunState["stages"] = [
  { id: "parse", label: "Parse floor plan geometry", status: "pending", duration_s: null, summary: "PDF / DXF walls, rooms, windows, doors" },
  { id: "stage", label: "Spatial staging and asset cache", status: "pending", duration_s: null, summary: "Disjoint zone solver · 0 Higgsfield credits" },
  { id: "window_view", label: "Real GPS window view", status: "pending", duration_s: null, summary: "Warsaw landmark azimuth + matched day/night sky" },
  { id: "export_3d", label: "Modular 3D shell and furniture", status: "pending", duration_s: null, summary: "RTX 4060 Blender 5.3 · 2K PBR + 3D plants" },
  { id: "build_ue5", label: "Headless UE 5.8 Lumen build", status: "pending", duration_s: null, summary: "UnrealEditor-Cmd · HWRT .umap + Material Instances" },
  { id: "deploy", label: "Live Pixel Streaming 2 deploy", status: "pending", duration_s: null, summary: "1080p60 NVENC + RemoteControl WebSocket" },
];

export function WorkflowStudio({
  open,
  onClose,
  apartments,
  activeAptId,
  onSelectApartment,
  onApartmentsRefresh,
}: Props) {
  const [aptSlug, setAptSlug] = useState("a210");
  const [mood, setMood] = useState<string>("warm_walnut_boucle");
  const [building, setBuilding] = useState<string>("mokotow-park");
  const [floor, setFloor] = useState<number>(4);
  const [azimuth, setAzimuth] = useState<number>(340);
  const [uploadedFile, setUploadedFile] = useState<{ filename: string; inputPath: string } | null>(null);
  const [uploading, setUploading] = useState(false);

  const [landmarks, setLandmarks] = useState<VisibleLandmark[]>([]);
  const [viewLabel, setViewLabel] = useState<string>("");

  const [runState, setRunState] = useState<WorkflowRunState | null>(null);
  const [isRunning, setIsRunning] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Live Warsaw GPS landmark calculation whenever building / floor / azimuth changes
  useEffect(() => {
    if (!open) return;
    const ctrl = new AbortController();
    fetch(
      `/api/window-view/compute?building=${encodeURIComponent(building)}&floor=${floor}&azimuth=${azimuth}`,
      { signal: ctrl.signal }
    )
      .then((r) => r.json())
      .then((d) => {
        if (d.ok) {
          setLandmarks(d.visible_landmarks || []);
          setViewLabel(d.resolved_view?.label || "");
        }
      })
      .catch(() => {});
    return () => ctrl.abort();
  }, [open, building, floor, azimuth]);

  // Poll workflow status while running or when switching aptSlug
  useEffect(() => {
    if (!open) return;
    let active = true;
    const fetchStatus = async () => {
      try {
        const r = await fetch(`/api/workflow/status?apt=${encodeURIComponent(aptSlug)}`);
        const d = await r.json();
        if (!active) return;
        if (d.run) setRunState(d.run);
        setIsRunning(Boolean(d.running));
        if (!d.running && d.run?.status === "completed") {
          onApartmentsRefresh();
        }
      } catch {
        // ignore
      }
    };
    fetchStatus();
    const timer = setInterval(fetchStatus, isRunning ? 1500 : 4000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [open, aptSlug, isRunning, onApartmentsRefresh]);

  if (!open) return null;

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    setErrorMsg(null);
    try {
      const buf = await file.arrayBuffer();
      const bytes = new Uint8Array(buf);
      let bin = "";
      for (let i = 0; i < bytes.length; i += 0x8000) {
        bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
      }
      const base64 = btoa(bin);
      const res = await fetch("/api/workflow/upload", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename: file.name, base64 }),
      });
      const data = await res.json();
      if (!data.ok) throw new Error(data.error || "Upload failed");
      setUploadedFile({ filename: data.filename, inputPath: data.inputPath });
      const slug = file.name.replace(/\.[^.]+$/, "").toLowerCase().replace(/[^a-z0-9]+/g, "_").slice(0, 18) || "custom";
      setAptSlug(slug);
    } catch (err) {
      setErrorMsg(String(err instanceof Error ? err.message : err));
    } finally {
      setUploading(false);
    }
  };

  const triggerRun = async (dryRun: boolean) => {
    setErrorMsg(null);
    try {
      const res = await fetch("/api/workflow/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          apt: aptSlug,
          mood,
          building,
          floor,
          azimuth,
          inputPath: uploadedFile?.inputPath || undefined,
          restage: Boolean(uploadedFile) || aptSlug !== "a27",
          dryRun,
          noDeploy: false,
          maxCredits: 15,
        }),
      });
      const data = await res.json();
      if (!data.ok) {
        setErrorMsg(data.error || "Could not start workflow");
        return;
      }
      setIsRunning(true);
    } catch (err) {
      setErrorMsg(String(err instanceof Error ? err.message : err));
    }
  };

  const stages = runState?.stages?.length ? runState.stages : DEFAULT_STAGES;
  const builtMatch = apartments.find((a) => a.id === aptSlug);

  return (
    <aside className="fixed inset-y-0 right-0 z-40 w-[430px] max-w-[95vw] bg-[var(--surface-solid)] border-l border-[var(--border)] flex flex-col shadow-2xl">
      {/* Header */}
      <div className="flex items-center justify-between px-5 py-4 border-b border-[var(--border)]">
        <div>
          <h2 className="text-[14px] font-medium text-[var(--ink)] tracking-[-0.01em]">
            Workflow Studio
          </h2>
          <p className="text-[12px] text-[var(--ink-muted)] mt-0.5">
            Floor plan to interactive UE 5.8 Lumen apartment ·{" "}
            <a href="/panel" className="text-[var(--accent)] underline underline-offset-2">Developer panel</a>
          </p>
        </div>
        <button
          onClick={onClose}
          className="w-8 h-8 rounded-lg flex items-center justify-center text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)] transition-colors cursor-pointer"
          aria-label="Close Workflow Studio"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      {/* Scrollable Body */}
      <div className="flex-1 overflow-y-auto arch-scroll px-5 py-4 space-y-5">
        {/* 1. Floor plan input */}
        <section className="space-y-2.5">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--ink-muted)]">
              1. Floor plan
            </span>
            <button
              onClick={() => fileInputRef.current?.click()}
              className="text-[12px] text-[var(--accent)] hover:underline flex items-center gap-1.5 cursor-pointer"
            >
              <FileUp className="w-3.5 h-3.5" />
              {uploading ? "Uploading…" : "Upload PDF / DXF"}
            </button>
            <input
              ref={fileInputRef}
              type="file"
              accept=".pdf,.dxf"
              onChange={handleFileChange}
              className="hidden"
            />
          </div>

          {uploadedFile ? (
            <div className="flex items-center justify-between px-3 py-2 rounded-lg border border-[var(--border-strong)] bg-[var(--surface-hover)] text-[12px]">
              <span className="truncate text-[var(--ink)]">{uploadedFile.filename}</span>
              <button
                onClick={() => setUploadedFile(null)}
                aria-label="Remove file"
                className="text-[var(--ink-muted)] hover:text-[var(--ink)] ml-2 cursor-pointer"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          ) : (
            <div className="grid grid-cols-2 gap-2">
              {SAMPLE_PLANS.map((sp) => {
                const active = aptSlug === sp.apt;
                return (
                  <button
                    key={sp.apt}
                    onClick={() => {
                      setAptSlug(sp.apt);
                      setBuilding(sp.building);
                      setFloor(sp.floor);
                      setAzimuth(sp.azimuth);
                      setMood(sp.mood);
                    }}
                    className={`text-left px-3 py-2 rounded-lg border transition-colors cursor-pointer ${
                      active
                        ? "border-[var(--accent)] bg-[var(--accent-dim)] text-[var(--ink)]"
                        : "border-[var(--border)] hover:border-[var(--border-strong)] text-[var(--ink-muted)]"
                    }`}
                  >
                    <div className="text-[12px] font-medium text-[var(--ink)]">{sp.apt.toUpperCase()}</div>
                    <div className="text-[11px] text-[var(--ink-muted)] truncate mt-0.5">{sp.label}</div>
                  </button>
                );
              })}
            </div>
          )}

          <div className="flex items-center gap-2">
            <label className="text-[11px] text-[var(--ink-muted)] shrink-0">Apartment ID</label>
            <input
              value={aptSlug}
              onChange={(e) => setAptSlug(e.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, ""))}
              className="flex-1 px-2.5 py-1.5 rounded-md bg-transparent border border-[var(--border)] text-[12px] text-[var(--ink)] focus:outline-none focus:border-[var(--accent)]"
              placeholder="e.g. a210"
            />
          </div>
        </section>

        {/* 2. Architectural Mood */}
        <section className="space-y-2">
          <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--ink-muted)]">
            2. Interior style
          </span>
          <div className="grid grid-cols-2 gap-2">
            {MOODS.map((m) => {
              const active = mood === m.id;
              return (
                <button
                  key={m.id}
                  onClick={() => setMood(m.id)}
                  className={`text-left px-3 py-2 rounded-lg border transition-colors cursor-pointer ${
                    active
                      ? "border-[var(--accent)] bg-[var(--accent-dim)]"
                      : "border-[var(--border)] hover:border-[var(--border-strong)]"
                  }`}
                >
                  <div className="text-[12px] font-medium text-[var(--ink)]">{m.label}</div>
                  <div className="text-[11px] text-[var(--ink-muted)] mt-0.5">{m.desc}</div>
                </button>
              );
            })}
          </div>
        </section>

        {/* 3. Real Warsaw Window View GPS */}
        <section className="space-y-2.5">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--ink-muted)]">
              3. Window view (Warsaw GPS)
            </span>
            <span className="text-[11px] text-[var(--accent)] tabular">{viewLabel || "Warsaw"}</span>
          </div>

          <select
            value={building}
            onChange={(e) => setBuilding(e.target.value)}
            className="w-full px-2.5 py-1.5 rounded-md bg-[var(--surface-solid)] border border-[var(--border)] text-[12px] text-[var(--ink)] focus:outline-none focus:border-[var(--accent)]"
          >
            {BUILDINGS.map((b) => (
              <option key={b.id} value={b.id}>
                {b.label}
              </option>
            ))}
          </select>

          <div className="grid grid-cols-2 gap-3 pt-1">
            <div>
              <div className="flex justify-between text-[11px] text-[var(--ink-muted)] mb-1.5">
                <span>Floor</span>
                <span className="tabular text-[var(--ink)]">{floor}F</span>
              </div>
              <input
                type="range"
                min={1}
                max={30}
                value={floor}
                onChange={(e) => setFloor(Number(e.target.value))}
                className="arch-range"
              />
            </div>
            <div>
              <div className="flex justify-between text-[11px] text-[var(--ink-muted)] mb-1.5">
                <span>Window azimuth</span>
                <span className="tabular text-[var(--ink)]">{azimuth}°</span>
              </div>
              <input
                type="range"
                min={0}
                max={355}
                step={5}
                value={azimuth}
                onChange={(e) => setAzimuth(Number(e.target.value))}
                className="arch-range"
              />
            </div>
          </div>

          {landmarks.length > 0 && (
            <div className="flex flex-wrap gap-1.5 pt-1">
              {landmarks.slice(0, 4).map((lm) => (
                <span
                  key={lm.name}
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md border border-[var(--border)] text-[11px] text-[var(--ink-muted)] tabular"
                >
                  <Compass className="w-3 h-3 text-[var(--accent)]" />
                  {lm.name} · {(lm.distance_m / 1000).toFixed(1)} km
                </span>
              ))}
            </div>
          )}
        </section>

        {/* 4. Pipeline Stage Status & Credit Guard */}
        <section className="space-y-2.5 pt-1 border-t border-[var(--border)]">
          <div className="flex items-center justify-between pt-2">
            <span className="text-[11px] font-medium uppercase tracking-[0.06em] text-[var(--ink-muted)]">
              4. Production pipeline
            </span>
            <span className="text-[11px] text-[var(--ok)] tabular">
              Higgsfield: {runState?.credits_used ?? 0} / 200 credits
            </span>
          </div>

          <div className="space-y-1.5">
            {stages.map((st) => (
              <div
                key={st.id}
                className="flex items-start gap-2.5 px-2.5 py-2 rounded-lg border border-[var(--border)]"
              >
                <div className="mt-0.5 shrink-0">
                  {st.status === "done" && <Check className="w-3.5 h-3.5 text-[var(--ok)]" />}
                  {st.status === "running" && <Loader2 className="w-3.5 h-3.5 text-[var(--accent)] animate-spin" />}
                  {st.status === "failed" && <AlertCircle className="w-3.5 h-3.5 text-[var(--err)]" />}
                  {(st.status === "pending" || st.status === "skipped") && (
                    <Circle className="w-3.5 h-3.5 text-[var(--ink-subtle)]" />
                  )}
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[12px] font-medium text-[var(--ink)]">{st.label}</span>
                    {st.duration_s != null && (
                      <span className="text-[11px] text-[var(--ink-subtle)] tabular">
                        {st.duration_s < 1 ? `${Math.round(st.duration_s * 1000)}ms` : `${st.duration_s.toFixed(1)}s`}
                      </span>
                    )}
                  </div>
                  {st.summary && (
                    <p className="text-[11px] text-[var(--ink-muted)] leading-snug mt-0.5 break-words">
                      {st.summary}
                    </p>
                  )}
                </div>
              </div>
            ))}
          </div>

          {errorMsg && (
            <div className="px-3 py-2 rounded-lg border border-[var(--err)]/40 text-[12px] text-[var(--err)]">
              {errorMsg}
            </div>
          )}
        </section>
      </div>

      {/* Footer Actions */}
      <div className="px-5 py-3.5 border-t border-[var(--border)] flex items-center gap-2">
        <button
          disabled={isRunning || !aptSlug}
          onClick={() => triggerRun(true)}
          className="px-3 py-2 rounded-lg border border-[var(--border-strong)] text-[12px] font-medium text-[var(--ink)] hover:bg-[var(--surface-hover)] disabled:opacity-45 transition-colors cursor-pointer"
        >
          Dry-run QA
        </button>
        <button
          disabled={isRunning || !aptSlug}
          onClick={() => triggerRun(false)}
          className="flex-1 flex items-center justify-center gap-1.5 px-3 py-2 rounded-lg bg-[var(--ink)] text-[var(--bg)] text-[12px] font-medium hover:opacity-90 disabled:opacity-45 transition-opacity cursor-pointer"
        >
          {isRunning ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
          {isRunning ? "Building in UE 5.8…" : "Build and deploy"}
        </button>
        {builtMatch && builtMatch.id !== activeAptId && (
          <button
            onClick={() => {
              onSelectApartment(builtMatch.id);
              onClose();
            }}
            className="px-3 py-2 rounded-lg border border-[var(--accent)] text-[var(--accent)] text-[12px] font-medium hover:bg-[var(--accent-dim)] flex items-center gap-1 cursor-pointer"
          >
            <Play className="w-3 h-3" />
            Open
          </button>
        )}
      </div>
    </aside>
  );
}

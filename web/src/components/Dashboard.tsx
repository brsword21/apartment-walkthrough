import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowUpRight, Check, Code2, Footprints, Plus, RefreshCw, Upload, X } from "lucide-react";
import { SetupGuide } from "./SetupGuide";

// Developer panel (/panel). Concept in web/DESIGN.md: an apartment's production is drawn like a dimension line
// from the unit plan to the walkthrough. Data from /api/dashboard (pipeline files), new apartments via POST /api/apartments.

interface Stage { id: string; label: string; status: string; duration_s?: number | null; summary?: string; started_at?: string }
interface Finding { kind: string; severity: string; items: string[]; plan_xy_m?: number[]; fix_hint?: string }
interface Apt {
  id: string;
  title: string;
  subtitle: string;
  live: boolean;
  running?: boolean;
  rooms?: number;
  areaM2?: number;
  intake: { address?: string; floor?: number; windows_facing?: string; azimuth?: number; style?: string; plans?: string[]; photos?: string[] } | null;
  run: { status: string; started_at?: string; finished_at?: string; updated_at?: string; error?: string | null; stages: Stage[] } | null;
  build: { actors: { exists: boolean; mtime?: string }; walkGrid: boolean; cameras: number };
  higgsfield: { models: number; textures: number } | null;
  props: { models: number; polyhaven: number; art: number; licences: Record<string, number>; credits: { title: string; author: string; url: string }[] } | null;
  qa: { generated_at?: string; total?: number; high?: number; findings: Finding[] } | null;
  windowViews: { file: string; url: string }[];
  windowViewMeta: { visible_landmarks?: { name: string }[] } | null;
  gallery: { id: string; label: string; url: string }[];
}
interface Data { higgsfield: { account: string | null; remaining: number | null; plan: string | null }; apartments: Apt[] }

// Production order for one apartment; typical durations (s) for estimating the finish
const LINE: { id: string; name: string; what: string; typical: number }[] = [
  { id: "intake", name: "Details", what: "Address turned into building coordinates, plus floor, window direction, style and reference photos.", typical: 3 },
  { id: "parse", name: "Plan", what: "Unit plan (PDF or DWG) read into walls, doors, windows and rooms with their areas.", typical: 25 },
  { id: "stage", name: "Staging", what: "Furniture, props and materials picked for the style and placed on the plan.", typical: 8 },
  { id: "window_view", name: "Window view", what: "Day and night panorama for this address, floor and window direction.", typical: 70 },
  { id: "export_3d", name: "3D scene", what: "Geometry and materials in Blender on the GPU, plus a walk map that keeps you out of the walls.", typical: 210 },
  { id: "build_ue5", name: "Unreal", what: "Daylight, materials, cameras and window views in Unreal Engine.", typical: 330 },
  { id: "qa", name: "QA", what: "Automatic check: overlapping furniture, furniture in walls, flicker, floating objects.", typical: 40 },
  { id: "deploy", name: "Publish", what: "Live walkthrough in the viewer on the apartment page.", typical: 25 },
];

type St = "done" | "run" | "todo" | "fail" | "warn" | "skip";

function code(id: string) {
  const m = /^([a-z]+)[-_]?(\d+)?/i.exec(id);
  if (!m) return id.toUpperCase();
  return (m[1].slice(0, 2) + (m[2] ? `-${m[2]}` : "")).toUpperCase();
}

function fmtDur(s?: number | null) {
  if (s == null) return "";
  if (s < 60) return `${Math.max(1, Math.round(s))} s`;
  return `${(s / 60).toFixed(1)} min`;
}

function fmtDate(iso?: string) {
  if (!iso) return "–";
  return new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

function stageState(a: Apt, id: string): { st: St; stage?: Stage } {
  const stage = a.run?.stages.find((s) => s.id === id);
  if (stage) {
    const map: Record<string, St> = { done: "done", running: "run", failed: "fail", error: "fail", skipped: "skip", pending: "todo" };
    let st = map[stage.status] ?? "todo";
    if (id === "qa" && st === "done" && (a.qa?.high ?? 0) > 0) st = "warn";
    return { st, stage };
  }
  // older runs without the "Details" and "QA" stages: state from files
  if (id === "intake") return { st: a.run ? "done" : "todo" };
  if (id === "qa") return { st: a.qa ? ((a.qa.high ?? 0) > 0 ? "warn" : "done") : "todo" };
  if (id === "deploy") return { st: a.live ? "done" : "todo" };
  return { st: "todo" };
}

// ---------------------------------------------------------------------------------------------------------------
// Production line (signature): ink runs up to the current stage tick, durations read like dimensions
// ---------------------------------------------------------------------------------------------------------------

function ProductionLine({ apt, selected, onSelect, now }: { apt: Apt; selected: string; onSelect: (id: string) => void; now: number }) {
  const states = LINE.map((l) => ({ ...l, ...stageState(apt, l.id) }));
  const runIdx = states.findIndex((s) => s.st === "run");
  const lastDone = states.reduce((acc, s, i) => (s.st === "done" || s.st === "warn" || s.st === "skip" ? i : acc), -1);
  const head = runIdx >= 0 ? runIdx : Math.max(0, lastDone);
  const n = LINE.length;
  const p = (head + 0.5) / n; // pencil tip position (centre of the tick)
  const remaining = runIdx >= 0 ? states.slice(runIdx).reduce((sum, s, i) => sum + (i === 0 ? Math.max(5, s.typical - (s.stage?.started_at ? (now - Date.parse(s.stage.started_at)) / 1000 : 0)) : s.typical), 0) : 0;
  const sheet = apt.build.actors.exists || apt.run ? `/apt-files/${apt.id}/plan/plan_sheet.png` : null;
  // The unit sheet is optional (sample apartments ship without it): hide the whole figure when it is missing or 404s.
  const [missingSheet, setMissingSheet] = useState<string | null>(null);
  const showSheet = Boolean(sheet) && missingSheet !== sheet;
  const render = apt.gallery[0]?.url;

  return (
    <section className="pl" aria-label="Production line">
      <div className="pl-ends">
        <figure className="pl-end" style={showSheet ? undefined : { visibility: "hidden" }} aria-hidden={showSheet ? undefined : true}>
          {showSheet && sheet ? <img src={sheet} alt="Unit plan" onError={() => setMissingSheet(sheet)} /> : <span />}
          <figcaption>Unit plan</figcaption>
        </figure>
        <div className="pl-track">
          <div className="pl-axis" aria-hidden="true">
            <span className="pl-base" style={{ left: `${50 / n}%`, right: `${50 / n}%` }} />
            <span className="pl-ink" style={{ left: `${50 / n}%`, width: `${100 - 100 / n}%`, transform: `scaleX(${Math.max(0, (p - 0.5 / n) / (1 - 1 / n))})` }} />
            <span className="pl-head-wrap" style={{ transform: `translateX(${p * 100}%)` }}>
              <span className={`pl-head ${runIdx >= 0 ? "is-running" : ""}`} />
            </span>
          </div>
          <ol className="pl-ticks" style={{ gridTemplateColumns: `repeat(${n}, 1fr)` }}>
            {states.map((s, i) => {
              const live = s.st === "run" && s.stage?.started_at ? (now - Date.parse(s.stage.started_at)) / 1000 : null;
              return (
                <li key={s.id}>
                  <button type="button" onClick={() => onSelect(s.id)} className={`pl-tick is-${s.st} ${selected === s.id ? "is-selected" : ""}`} aria-current={i === runIdx ? "step" : undefined}>
                    <span className="pl-dim">{live != null ? fmtDur(live) : s.st === "done" || s.st === "warn" ? fmtDur(s.stage?.duration_s) || "✓" : s.st === "fail" ? "error" : s.st === "skip" ? "skipped" : ""}</span>
                    <span className="pl-mark" aria-hidden="true" />
                    <span className="pl-name">{s.name}</span>
                  </button>
                </li>
              );
            })}
          </ol>
        </div>
        <figure className="pl-end">
          {render ? <img src={render} alt="Walkthrough frame" /> : <span />}
          <figcaption>Walkthrough</figcaption>
        </figure>
      </div>
      <p className="pl-status tabular">
        {runIdx >= 0
          ? `In progress: ${states[runIdx].name} · about ${fmtDur(remaining)} left`
          : apt.run?.status === "failed"
          ? `Stopped at: ${states.find((s) => s.st === "fail")?.name ?? "?"}`
          : apt.live
          ? "Walkthrough is live"
          : apt.run?.status === "completed"
          ? "Ready to publish"
          : apt.build.actors.exists
          ? "Ready to publish"
          : "Waiting to start"}
      </p>
    </section>
  );
}

function StageNote({ apt, id }: { apt: Apt; id: string }) {
  const line = LINE.find((l) => l.id === id)!;
  const { st, stage } = stageState(apt, id);
  const idx = LINE.findIndex((l) => l.id === id);
  const next = LINE[idx + 1];
  const label: Record<St, string> = { done: "done", run: "in progress", todo: "waiting", fail: "error", warn: "done, needs fixes", skip: "skipped" };
  return (
    <section className="sheet stage-note" aria-live="polite">
      <div className="stage-note-head">
        <h3>{line.name}</h3>
        <span className={`stage-pill is-${st}`}>{label[st]}</span>
        {stage?.duration_s != null && <span className="mono">{fmtDur(stage.duration_s)}</span>}
      </div>
      <p className="stage-what">{line.what}</p>
      {stage?.summary && <p className="stage-log mono">{stage.summary}</p>}
      {st === "fail" && apt.run?.error && <p className="stage-log mono is-err">{apt.run.error}</p>}
      {next && <p className="stage-next">Next: {next.name}</p>}
    </section>
  );
}

// ---------------------------------------------------------------------------------------------------------------
// New apartment wizard: Address · Plans · Photos and style · Review
// ---------------------------------------------------------------------------------------------------------------

const FACINGS: { id: string; short: string; label: string; deg: number }[] = [
  { id: "N", short: "N", label: "north", deg: 0 }, { id: "NE", short: "NE", label: "north-east", deg: 45 }, { id: "E", short: "E", label: "east", deg: 90 }, { id: "SE", short: "SE", label: "south-east", deg: 135 },
  { id: "S", short: "S", label: "south", deg: 180 }, { id: "SW", short: "SW", label: "south-west", deg: 225 }, { id: "W", short: "W", label: "west", deg: 270 }, { id: "NW", short: "NW", label: "north-west", deg: 315 },
];
const STYLES = ["Warm minimalism, walnut, bouclé", "Japandi, light wood, linen", "Milanese luxury, marble, terracotta", "Dark editorial, graphite and brass"];
const STEPS = ["Address", "Plans", "Photos and style", "Review"];

function readFile(f: File): Promise<{ filename: string; base64: string }> {
  return new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => res({ filename: f.name, base64: String(r.result).split(",")[1] ?? "" });
    r.onerror = () => rej(r.error);
    r.readAsDataURL(f);
  });
}

function Drop({ accept, files, onFiles, label, hint, images }: { accept: string; files: File[]; onFiles: (f: File[]) => void; label: string; hint: string; images?: boolean }) {
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const previews = useMemo(() => (images ? files.map((f) => URL.createObjectURL(f)) : []), [files, images]);
  useEffect(() => () => previews.forEach((u) => URL.revokeObjectURL(u)), [previews]);
  return (
    <div>
      <button
        type="button"
        className={`drop ${over ? "is-over" : ""}`}
        onClick={() => input.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); onFiles([...files, ...Array.from(e.dataTransfer.files)]); }}
      >
        <Upload className="w-5 h-5" strokeWidth={1.6} />
        <span className="drop-label">{label}</span>
        <span className="drop-hint">{hint}</span>
      </button>
      <input ref={input} type="file" accept={accept} multiple hidden onChange={(e) => onFiles([...files, ...Array.from(e.target.files ?? [])])} />
      {files.length > 0 && (
        <ul className={images ? "drop-grid" : "drop-list"}>
          {files.map((f, i) => (
            <li key={`${f.name}-${i}`}>
              {images ? <img src={previews[i]} alt={f.name} /> : <span className="mono">{f.name}</span>}
              {!images && <span className="mono drop-size">{(f.size / 1024 / 1024).toFixed(1)} MB</span>}
              <button type="button" aria-label={`Remove ${f.name}`} onClick={() => onFiles(files.filter((_, j) => j !== i))}>
                <X className="w-3.5 h-3.5" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Compass({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <div className="compass" role="radiogroup" aria-label="Main window direction">
      <svg viewBox="-60 -60 120 120" aria-hidden="true">
        <circle r="44" className="compass-ring" />
        {Array.from({ length: 72 }).map((_, i) => (
          <line key={i} x1="0" y1={i % 9 === 0 ? -44 : -44} x2="0" y2={i % 9 === 0 ? -36 : -41} transform={`rotate(${i * 5})`} className="compass-tick" />
        ))}
        {value && (
          <g transform={`rotate(${FACINGS.find((f) => f.id === value)?.deg ?? 0})`} className="compass-needle">
            <path d="M0 -40 L5 0 L0 6 L-5 0 Z" />
          </g>
        )}
      </svg>
      {FACINGS.map((f) => {
        const r = 54;
        const a = ((f.deg - 90) * Math.PI) / 180;
        return (
          <button
            key={f.id}
            type="button"
            role="radio"
            aria-checked={value === f.id}
            aria-label={f.label}
            className={`compass-opt ${value === f.id ? "is-on" : ""}`}
            style={{ left: `calc(50% + ${Math.cos(a) * r}%)`, top: `calc(50% + ${Math.sin(a) * r}%)` }}
            onClick={() => onChange(f.id)}
          >
            {f.short}
          </button>
        );
      })}
    </div>
  );
}

function NewApartment({ onCancel, onCreated }: { onCancel: () => void; onCreated: (id: string) => void }) {
  const [step, setStep] = useState(0);
  const [f, setF] = useState({ address: "", title: "", floor: "", buildingFloors: "", facing: "", style: "" });
  const [plans, setPlans] = useState<File[]>([]);
  const [photos, setPhotos] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setF((s) => ({ ...s, [k]: e.target.value }));
  const canNext = [f.address.trim().length > 4 && f.floor !== "" && f.facing !== "", plans.length > 0, true, true][step];
  const missing = ["Enter the address, floor and window direction.", "Add at least one plan.", "", ""][step];

  const submit = async () => {
    setBusy(true);
    setErr(null);
    try {
      const body = {
        address: f.address.trim(),
        title: f.title.trim() || undefined,
        floor: Number(f.floor),
        buildingFloors: f.buildingFloors ? Number(f.buildingFloors) : undefined,
        windowsFacing: f.facing,
        style: f.style.trim(),
        plans: await Promise.all(plans.map(readFile)),
        photos: await Promise.all(photos.map(readFile)),
      };
      const r = await fetch("/api/apartments", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const d = await r.json();
      if (!d.ok) throw new Error(d.error || "Could not create the apartment.");
      if (d.run && !d.run.ok) throw new Error(`Apartment saved, but production did not start: ${d.run.error}`);
      onCreated(d.id);
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };

  return (
    <main className="wiz" aria-labelledby="wiz-h">
      <header className="wiz-head">
        <h2 id="wiz-h">New apartment</h2>
        <button type="button" className="btn" onClick={onCancel}>Cancel</button>
      </header>
      <ol className="wiz-steps" style={{ gridTemplateColumns: `repeat(${STEPS.length}, 1fr)` }}>
        <span className="wiz-ink" style={{ transform: `scaleX(${step / (STEPS.length - 1)})` }} aria-hidden="true" />
        {STEPS.map((s, i) => (
          <li key={s} className={i < step ? "is-done" : i === step ? "is-now" : ""}>
            <button type="button" disabled={i > step} onClick={() => setStep(i)}>
              <span className="pl-mark" aria-hidden="true" />
              <span>{s}</span>
            </button>
          </li>
        ))}
      </ol>

      <section className="sheet wiz-body">
        {step === 0 && (
          <div className="wiz-grid">
            <div className="wiz-fields">
              <label className="fld">
                <span>Building address</span>
                <input autoFocus value={f.address} onChange={set("address")} placeholder="Plac Defilad 1, Warsaw" />
                <small>Used to work out the window view, with coordinates from OpenStreetMap.</small>
              </label>
              <label className="fld">
                <span>Name in the panel <em>optional</em></span>
                <input value={f.title} onChange={set("title")} placeholder="Riverside, unit 12" />
              </label>
              <div className="fld-row">
                <label className="fld">
                  <span>Floor</span>
                  <input inputMode="numeric" value={f.floor} onChange={set("floor")} placeholder="3" />
                </label>
                <label className="fld">
                  <span>Floors in building <em>optional</em></span>
                  <input inputMode="numeric" value={f.buildingFloors} onChange={set("buildingFloors")} placeholder="8" />
                </label>
              </div>
            </div>
            <div className="fld">
              <span>Main windows face</span>
              <Compass value={f.facing} onChange={(v) => setF((s) => ({ ...s, facing: v }))} />
              <small>{f.facing ? `Facing ${FACINGS.find((x) => x.id === f.facing)?.label}` : "Pick a direction on the compass."}</small>
            </div>
          </div>
        )}
        {step === 1 && (
          <Drop
            accept=".pdf,.dwg,.dxf,.png,.jpg,.jpeg"
            files={plans}
            onFiles={setPlans}
            label="Drop unit plans here or click to choose"
            hint="PDF from the sales office or DWG/DXF from the architect. The first PDF or DXF is read as the plan; the rest are kept for reference."
          />
        )}
        {step === 2 && (
          <div className="wiz-grid">
            <Drop accept="image/*" files={photos} onFiles={setPhotos} images label="Photos or renders to match" hint="Furniture, materials and mood from these photos go into the staging. Optional." />
            <label className="fld">
              <span>Interior style</span>
              <textarea rows={6} value={f.style} onChange={set("style")} placeholder="E.g. warm minimalism, light oak, linen, brass lamps, no black" />
              <span className="chips">
                {STYLES.map((s) => (
                  <button key={s} type="button" className="chip" onClick={() => setF((x) => ({ ...x, style: x.style ? `${x.style}; ${s}` : s }))}>{s}</button>
                ))}
              </span>
            </label>
          </div>
        )}
        {step === 3 && (
          <div className="wiz-summary">
            <dl>
              <div><dt>Address</dt><dd>{f.address}{f.title ? ` · ${f.title}` : ""}</dd></div>
              <div><dt>Floor and windows</dt><dd>Floor {f.floor}{f.buildingFloors ? ` of ${f.buildingFloors}` : ""} · facing {FACINGS.find((x) => x.id === f.facing)?.label}</dd></div>
              <div><dt>Plans</dt><dd className="mono">{plans.map((p) => p.name).join(", ")}</dd></div>
              <div><dt>Photos</dt><dd>{photos.length ? `${photos.length} ${photos.length === 1 ? "file" : "files"}` : "none"}</dd></div>
              <div><dt>Style</dt><dd>{f.style || "default, warm minimalism"}</dd></div>
            </dl>
            <p className="wiz-note">
              Production runs stage by stage: details, plan, staging, window view, 3D scene, Unreal, QA, publish. It usually takes about 12 minutes on the GPU. The window view from an image model costs about $0.30; library furniture uses no Higgsfield credits.
            </p>
          </div>
        )}
      </section>

      {err && <p className="wiz-err" role="alert">{err}</p>}
      <footer className="wiz-foot">
        <button type="button" className="btn" disabled={step === 0} onClick={() => setStep((s) => s - 1)}>Back</button>
        <span className="wiz-missing">{!canNext ? missing : ""}</span>
        {step < STEPS.length - 1 ? (
          <button type="button" className="btn is-primary" disabled={!canNext} onClick={() => setStep((s) => s + 1)}>Next: {STEPS[step + 1].toLowerCase()}</button>
        ) : (
          <button type="button" className="btn is-primary" disabled={busy} onClick={submit}>{busy ? "Uploading plans…" : "Start production"}</button>
        )}
      </footer>
    </main>
  );
}

// ---------------------------------------------------------------------------------------------------------------
// Panel
// ---------------------------------------------------------------------------------------------------------------

const KIND: Record<string, string> = { overlap: "Overlapping furniture", in_wall: "Furniture in wall", z_fight: "Flicker", floating: "Floating" };

export function Dashboard() {
  const [data, setData] = useState<Data | null>(null);
  const [sel, setSel] = useState<string | null>(() => new URLSearchParams(location.search).get("apt"));
  const [stage, setStage] = useState<string | null>(null);
  const [mode, setMode] = useState<"apt" | "new" | "setup">(() => (/^\/panel\/(new|nowe)/.test(location.pathname) ? "new" : location.pathname.startsWith("/panel/setup") ? "setup" : "apt"));
  const [copied, setCopied] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [credits, setCredits] = useState(false);
  const [now, setNow] = useState(() => Date.now());

  const load = useCallback(
    () =>
      fetch("/api/dashboard")
        .then((r) => r.json())
        .then((d: Data) => {
          setData(d);
          setErr(null);
          setSel((s) => s ?? d.apartments.find((a) => a.running)?.id ?? d.apartments.find((a) => a.live)?.id ?? d.apartments[0]?.id ?? null);
        })
        .catch(() => setErr("Cannot reach the panel server (port 4000). Run pnpm dev in web/.")),
    []
  );
  useEffect(() => {
    document.title = "Developer panel";
    load();
  }, [load]);
  const anyRunning = Boolean(data?.apartments.some((a) => a.running));
  useEffect(() => {
    if (!anyRunning) return;
    const t = window.setInterval(() => { load(); }, 3000);
    const c = window.setInterval(() => setNow(Date.now()), 1000);
    return () => { window.clearInterval(t); window.clearInterval(c); };
  }, [anyRunning, load]);

  const apt = useMemo(() => data?.apartments.find((a) => a.id === sel) ?? null, [data, sel]);
  useEffect(() => {
    if (!apt) return;
    const run = LINE.find((l) => stageState(apt, l.id).st === "run");
    setStage((s) => (run ? run.id : s && LINE.some((l) => l.id === s) ? s : "qa"));
  }, [apt]);

  const go = (m: "apt" | "new" | "setup", id?: string) => {
    setMode(m);
    if (id) setSel(id);
    history.replaceState(null, "", m === "new" ? "/panel/new" : m === "setup" ? "/panel/setup" : `/panel${id || sel ? `?apt=${id || sel}` : ""}`);
    document.querySelector(".dash")?.scrollTo(0, 0);
  };

  // embed code for the apartment page: the viewer for one apartment (/?apt=<id>)
  const copyEmbed = (a: Apt) => {
    const src = `${location.origin}/?apt=${a.id}`;
    const html = `<iframe src="${src}" title="Walkthrough: ${a.title}" allow="fullscreen; autoplay" style="width:100%;aspect-ratio:16/9;border:0"></iframe>`;
    navigator.clipboard?.writeText(html).then(() => { setCopied(true); window.setTimeout(() => setCopied(false), 1600); });
  };

  const openWalk = async (a: Apt) => {
    if (!a.live) await fetch("/api/apartments/switch", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ aptId: a.id }) }).catch(() => null);
    location.href = "/";
  };

  const redlines = (apt?.qa?.findings ?? []).filter((f) => f.severity === "high" || f.severity === "medium");
  const minor = (apt?.qa?.total ?? apt?.qa?.findings.length ?? 0) - redlines.length;

  return (
    <div className="dash">
      <a href="#main" className="skip">Skip to content</a>
      <header className="dash-bar">
        <a href="/panel" className="dash-brand" onClick={(e) => { e.preventDefault(); go("apt"); }}>
          Developer panel
        </a>
        <div className="dash-bar-right">
          {data?.higgsfield.remaining != null && (
            <span className="titleblock" title={data.higgsfield.account ?? ""}>
              <span>Higgsfield{data.higgsfield.plan ? ` ${data.higgsfield.plan}` : ""}</span>
              <b className="mono">{data.higgsfield.remaining.toLocaleString("en-GB")}</b>
              <span>credits</span>
            </span>
          )}
          <button type="button" className={`btn ${mode === "setup" ? "is-on" : ""}`} onClick={() => go(mode === "setup" ? "apt" : "setup")}>
            Setup guide
          </button>
          <button type="button" className="btn is-icon" aria-label="Refresh" onClick={load}>
            <RefreshCw className="w-4 h-4" strokeWidth={1.7} />
          </button>
          <button type="button" className="btn is-primary" onClick={() => go("new")}>
            <Plus className="w-4 h-4" strokeWidth={2} />
            New apartment
          </button>
        </div>
      </header>
      {err && <p className="dash-err" role="alert">{err}</p>}

      {mode === "setup" ? (
        <div className="dash-cols is-wide"><SetupGuide /></div>
      ) : (
      <div className="dash-cols">
        <nav className="register" aria-label="Apartment register">
          <h2 className="register-h">Apartments</h2>
          <ul>
            {(data?.apartments ?? []).map((a) => {
              const n = a.qa ? (a.qa.findings.filter((f) => f.severity !== "low").length) : null;
              return (
                <li key={a.id}>
                  <button type="button" className={`reg-row ${a.id === sel && mode === "apt" ? "is-on" : ""}`} onClick={() => go("apt", a.id)}>
                    <span className="mono reg-code">{code(a.id)}</span>
                    <span className="reg-main">
                      <span className="reg-title">{a.title}</span>
                      <span className="reg-sub">{a.subtitle}</span>
                    </span>
                    <span className={`reg-state ${a.running ? "is-run" : a.live ? "is-live" : ""}`}>
                      {a.running ? "in production" : a.live ? "live" : a.run?.status === "failed" ? "error" : n ? `${n} ${n === 1 ? "fix" : "fixes"}` : "ready"}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
          {!data && !err && <p className="reg-empty">Loading apartments…</p>}
        </nav>

        {mode === "new" ? (
          <NewApartment onCancel={() => go("apt")} onCreated={(id) => { go("apt", id); load(); }} />
        ) : apt ? (
          <main id="main" className="apt" key={apt.id}>
            <header className="apt-head">
              <div>
                <p className="mono apt-code">{code(apt.id)}</p>
                <h1>{apt.title}</h1>
                <p className="apt-sub tabular">
                  {[apt.intake?.address ?? apt.subtitle, apt.intake && apt.areaM2 ? `${apt.areaM2.toFixed(2)} m²` : null, apt.rooms ? `${apt.rooms} ${apt.rooms === 1 ? "room" : "rooms"}` : null, apt.build.actors.exists ? `built ${fmtDate(apt.build.actors.mtime)}` : null].filter(Boolean).join(" · ")}
                </p>
              </div>
              <div className="apt-actions">
                <button type="button" className="btn" disabled={!apt.build.actors.exists} onClick={() => copyEmbed(apt)}>
                  {copied ? <Check className="w-4 h-4" strokeWidth={2} /> : <Code2 className="w-4 h-4" strokeWidth={1.7} />}
                  {copied ? "Code copied" : "Copy embed code"}
                </button>
                <button type="button" className="btn is-primary" disabled={!apt.build.actors.exists} onClick={() => openWalk(apt)}>
                  <Footprints className="w-4 h-4" strokeWidth={1.7} />
                  {apt.live ? "Open walkthrough" : "Publish and open"}
                </button>
              </div>
            </header>

            <ProductionLine apt={apt} selected={stage ?? "qa"} onSelect={setStage} now={now} />
            {stage && <StageNote apt={apt} id={stage} />}

            <div className="apt-grid">
              <section className="sheet">
                <div className="sheet-head">
                  <h3>Fixes</h3>
                  {apt.qa?.generated_at && <span className="mono muted">{fmtDate(apt.qa.generated_at)}</span>}
                </div>
                {!apt.qa && <p className="empty">QA runs once the scene is built. It checks for overlapping furniture, furniture in walls, flicker and floating objects.</p>}
                {apt.qa && redlines.length === 0 && <p className="empty">No red or yellow issues{minor > 0 ? `; ${minor} minor ${minor === 1 ? "issue" : "issues"} hidden` : ""}.</p>}
                {redlines.length > 0 && (
                  <>
                    <ul className="redlines">
                      {redlines.map((f, i) => (
                        <li key={i} className={`is-${f.severity}`}>
                          <span className="rl-kind">{KIND[f.kind] ?? f.kind}</span>
                          <span className="rl-fix">{f.fix_hint}</span>
                          <span className="mono rl-where">{f.plan_xy_m ? `${f.plan_xy_m[0].toFixed(1)} × ${f.plan_xy_m[1].toFixed(1)} m` : ""}</span>
                        </li>
                      ))}
                    </ul>
                    {minor > 0 && <p className="muted small">{minor} minor {minor === 1 ? "issue" : "issues"} hidden.</p>}
                  </>
                )}
              </section>

              <div className="apt-side">
                <section className="sheet">
                  <h3>Window view</h3>
                  {apt.windowViews.filter((w) => !/_old/.test(w.file)).length ? (
                    <div className="views">
                      {apt.windowViews.filter((w) => !/_old/.test(w.file) && /day|night/.test(w.file)).slice(0, 2).map((w) => (
                        <a key={w.file} href={w.url} target="_blank" rel="noreferrer" className="view">
                          <img src={w.url} alt={/night/.test(w.file) ? "Window view at night" : "Window view by day"} loading="lazy" />
                          <span>{/night/.test(w.file) ? "night" : "day"}</span>
                        </a>
                      ))}
                    </div>
                  ) : (
                    <p className="empty">The panorama is made from the address in the “Window view” stage.</p>
                  )}
                  {apt.windowViewMeta?.visible_landmarks?.length ? <p className="muted small">Visible from the windows: {apt.windowViewMeta.visible_landmarks.slice(0, 5).map((l) => l.name).join(", ")}.</p> : null}
                </section>

                <section className="sheet">
                  <h3>Models and licences</h3>
                  {apt.props ? (
                    <>
                      <dl className="counts">
                        <div><dt>Sketchfab</dt><dd className="mono">{apt.props.models}</dd></div>
                        <div><dt>Poly Haven</dt><dd className="mono">{apt.props.polyhaven}</dd></div>
                        <div><dt>Artwork</dt><dd className="mono">{apt.props.art}</dd></div>
                        {apt.higgsfield && <div><dt>Higgsfield</dt><dd className="mono">{apt.higgsfield.models + apt.higgsfield.textures}</dd></div>}
                      </dl>
                      <p className="muted small">CC BY models need author credits on the apartment page.</p>
                      {apt.props.credits.length > 0 && (
                        <button type="button" className="link" onClick={() => setCredits((v) => !v)}>{credits ? "Hide credits" : `Credits (${apt.props.credits.length})`}</button>
                      )}
                      {credits && (
                        <ul className="credits">
                          {apt.props.credits.map((c, i) => (
                            <li key={i}><a href={c.url} target="_blank" rel="noreferrer">{c.title}</a> · {c.author}</li>
                          ))}
                        </ul>
                      )}
                    </>
                  ) : (
                    <p className="empty">{apt.higgsfield ? `Higgsfield: ${apt.higgsfield.models} models, ${apt.higgsfield.textures} textures.` : "The model list is made in the staging stage."}</p>
                  )}
                </section>
              </div>
            </div>

            {apt.gallery.length > 0 && (
              <section className="sheet">
                <h3>Shots</h3>
                <div className="shots">
                  {apt.gallery.slice(0, 8).map((g) => (
                    <a key={g.id} href={g.url} target="_blank" rel="noreferrer" className="view">
                      <img src={g.url} alt={g.label} loading="lazy" />
                      <span>{g.label.toLowerCase()}</span>
                    </a>
                  ))}
                </div>
              </section>
            )}
            <a href="/" className="link">Buyer viewer <ArrowUpRight className="inline w-3.5 h-3.5" /></a>
          </main>
        ) : (
          <main id="main" className="apt">
            <p className="empty">No apartments yet. Add the first one with “New apartment”.</p>
          </main>
        )}
      </div>
      )}
    </div>
  );
}

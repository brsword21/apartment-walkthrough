import { useMemo } from "react";
import { Footprints } from "lucide-react";
import type { WalkPose } from "../types";

// Sketch: 2D plan (metres, y down), rooms with their areas, "you are here" with the view direction.
// Clicking a room moves the walk to its centre.

export interface SketchData {
  // Developer's unit plan (original PDF as an image); PDF point = plan metres · k + offset
  sheet?: { url: string; page_pt: [number, number]; m_to_pt: { k: number; ox: number; oy: number }; source?: string } | null;
  size_m: [number, number];
  rooms: { n: number; name: string; m2: number; outdoor: boolean; rects: number[][]; centroid: [number, number]; bbox: number[] }[];
  walls: number[][][][]; // wall = rings (outline and holes), metres
  doors: { hinge: number[]; end: number[] }[];
  windows: { a: number[]; b: number[] }[];
}

// Room names as they appear on Polish developer plans, mapped to English. Unknown names are kept, capitalised.
const NAMES: Record<string, string> = {
  "pok. dzienny z aneksem kuch.": "Living room with kitchen",
  "pokój dzienny z aneksem kuchennym": "Living room with kitchen",
  "salon z aneksem kuchennym": "Living room with kitchen",
  "salon z kuchnią": "Living room with kitchen",
  "salon": "Living room",
  "pokój dzienny": "Living room",
  "kuchnia": "Kitchen",
  "sypialnia": "Bedroom",
  "pokój": "Room",
  "łazienka": "Bathroom",
  "wc": "WC",
  "przedpokój": "Hall",
  "hol": "Hall",
  "garderoba": "Walk-in closet",
  "loggia": "Loggia",
  "balkon": "Balcony",
  "taras": "Terrace",
};

export function roomName(raw: string) {
  const t = raw.trim();
  const k = t.toLowerCase();
  if (NAMES[k]) return NAMES[k];
  // numbered rooms, e.g. "sypialnia 2" -> "Bedroom 2"
  const m = /^(.*?)\s+(\d+)$/.exec(k);
  if (m && NAMES[m[1]]) return `${NAMES[m[1]]} ${m[2]}`;
  return t.charAt(0).toUpperCase() + t.slice(1);
}

export function PlanSketch({
  open,
  sketch,
  pose,
  onPickRoom,
  onClose,
}: {
  open: boolean;
  sketch: SketchData | null | undefined;
  pose: WalkPose | null;
  onPickRoom: (room: SketchData["rooms"][number]) => void;
  onClose: () => void;
}) {
  const geo = useMemo(() => {
    if (!sketch) return null;
    const [W, H] = sketch.size_m;
    const total = sketch.rooms.filter((r) => !r.outdoor).reduce((s, r) => s + (r.m2 || 0), 0);
    return { W, H, total };
  }, [sketch]);

  if (!sketch || !geo) return null;
  const { W, H } = geo;
  // position from UE space (cm, apartment centre = 0,0) to plan metres
  const me = pose ? { x: pose.x / 100 + W / 2, y: pose.y / 100 + H / 2, yaw: pose.yaw } : null;
  const pad = 0.6;

  return (
    <div className={`sketch-root ${open ? "is-open" : ""}`} aria-hidden={!open}>
      <section className="sketch-card" aria-label="Apartment sketch">
        <header className="flex items-end justify-between gap-6 mb-4">
          <div>
            <h2 className="text-[24px] font-semibold tracking-[-0.015em] text-[var(--ink)]">Apartment sketch</h2>
            <p className="text-[14px] text-[var(--ink-muted)] mt-1 tabular">
              {geo.total.toFixed(2)} m² · click a room to go there
            </p>
          </div>
          <button type="button" onClick={onClose} className="h-10 px-4 rounded-full border border-[var(--border-strong)] text-[13.5px] text-[var(--ink)] hover:bg-[var(--surface-hover)] flex items-center gap-2 cursor-pointer">
            <Footprints className="w-4 h-4" strokeWidth={1.75} />
            Back to walk
          </button>
        </header>

        {sketch.sheet ? (
          <div className="sketch-sheet">
            <img src={sketch.sheet.url} alt="Developer's unit plan" draggable={false} />
            {(() => {
              const { k, ox, oy } = sketch.sheet!.m_to_pt;
              const [PW, PH] = sketch.sheet!.page_pt;
              const X = (m: number) => m * k + ox;
              const Y = (m: number) => m * k + oy;
              return (
                <svg viewBox={`0 0 ${PW} ${PH}`} className="sketch-overlay" role="img" aria-label="Rooms on the unit plan">
                  {sketch.rooms.map((r) => (
                    <g key={r.n} className="sk-hit" onClick={() => onPickRoom(r)} role="button" tabIndex={0} aria-label={`Go to ${roomName(r.name)}`} onKeyDown={(e) => e.key === "Enter" && onPickRoom(r)}>
                      <title>{`${roomName(r.name)} · ${(r.m2 || 0).toFixed(2)} m²`}</title>
                      {r.rects.map((q, i) => (
                        <rect key={i} x={X(q[0])} y={Y(q[1])} width={Math.max(0.01, (q[2] - q[0]) * k)} height={Math.max(0.01, (q[3] - q[1]) * k)} />
                      ))}
                    </g>
                  ))}
                  {me && (
                    <g transform={`translate(${X(me.x)} ${Y(me.y)}) rotate(${me.yaw}) scale(${k / 1.0})`} className="sk-me">
                      <path d="M0 0 L1.6 -0.75 A1.75 1.75 0 0 1 1.6 0.75 Z" className="sk-me-cone" />
                      <circle r="0.24" className="sk-me-dot" />
                    </g>
                  )}
                </svg>
              );
            })()}
          </div>
        ) : (
        <svg viewBox={`${-pad} ${-pad} ${W + 2 * pad} ${H + 2 * pad}`} className="sketch-svg" role="img" aria-label="Apartment plan">
            <defs>
              <pattern id="sk-hatch" width="0.18" height="0.18" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                <line x1="0" y1="0" x2="0" y2="0.18" stroke="var(--border-strong)" strokeWidth="0.03" />
              </pattern>
            </defs>
  
            {sketch.rooms.map((r) => (
              <g key={r.n} className="sk-room" onClick={() => onPickRoom(r)} role="button" tabIndex={0} aria-label={`Go to ${roomName(r.name)}`} onKeyDown={(e) => e.key === "Enter" && onPickRoom(r)}>
                {r.rects.map((q, i) => (
                  <rect key={i} x={q[0]} y={q[1]} width={Math.max(0.001, q[2] - q[0])} height={Math.max(0.001, q[3] - q[1])} fill={r.outdoor ? "url(#sk-hatch)" : undefined} className="sk-room-fill" />
                ))}
              </g>
            ))}
  
            {sketch.walls.map((rings, i) => (
              <path key={i} d={rings.map((ring) => "M" + ring.map((p) => `${p[0]},${p[1]}`).join("L") + "Z").join(" ")} fillRule="evenodd" className="sk-wall" />
            ))}
  
            {sketch.windows.map((w, i) => (
              <line key={i} x1={w.a[0]} y1={w.a[1]} x2={w.b[0]} y2={w.b[1]} className="sk-window" />
            ))}
  
            {sketch.doors.map((d, i) => {
              const r = Math.hypot(d.end[0] - d.hinge[0], d.end[1] - d.hinge[1]);
              return <circle key={i} cx={d.hinge[0]} cy={d.hinge[1]} r={r} className="sk-door" />;
            })}
  
            {sketch.rooms.map((r) => {
              const [cx, cy] = r.centroid;
              const name = roomName(r.name);
              // shrink long names to fit narrow rooms (Inter 600 is about 0.56 em per character)
              const fit = Math.min(0.36, ((r.bbox[2] - r.bbox[0]) * 0.9) / (name.length * 0.56));
              return (
                <g key={`l${r.n}`} className="sk-label" transform={`translate(${cx} ${cy})`}>
                  <text y="-0.08" textAnchor="middle" className="sk-label-name" style={{ fontSize: `${Math.max(0.22, fit)}px` }}>{name}</text>
                  <text y="0.42" textAnchor="middle" className="sk-label-m2">{(r.m2 || 0).toFixed(2)} m²</text>
                </g>
              );
            })}
  
            {me && (
              <g transform={`translate(${me.x} ${me.y}) rotate(${me.yaw})`} className="sk-me">
                <path d="M0 0 L1.6 -0.75 A1.75 1.75 0 0 1 1.6 0.75 Z" className="sk-me-cone" />
                <circle r="0.22" className="sk-me-dot" />
              </g>
            )}
          </svg>
        )}
        <p className="text-[12.5px] text-[var(--ink-subtle)] mt-3">
          The orange dot is where you stand in the walk; the wedge shows where you are looking.{sketch.sheet ? " Unit plan from the developer." : ""}
        </p>
      </section>
    </div>
  );
}

import { useState } from "react";
import { Box, Footprints, Map as MapIcon } from "lucide-react";
import type { ViewMode, ViewportControl, VirtualKey } from "./PixelStreamViewport";

// ---------------------------------------------------------------------------------------------------------------
// View switcher: Walk · 3D plan · Sketch
// ---------------------------------------------------------------------------------------------------------------

const MODES: { id: ViewMode; label: string; icon: typeof Footprints }[] = [
  { id: "walk", label: "Walk", icon: Footprints },
  { id: "plan3d", label: "3D plan", icon: Box },
  { id: "sketch", label: "Sketch", icon: MapIcon },
];

export function ModeSwitch({ mode, onChange }: { mode: ViewMode; onChange: (m: ViewMode) => void }) {
  return (
    <div role="tablist" aria-label="Apartment view" className="arch-panel rounded-full p-1 flex items-center gap-0.5">
      {MODES.map(({ id, label, icon: Icon }) => {
        const active = id === mode;
        return (
          <button
            key={id}
            role="tab"
            aria-selected={active}
            onClick={() => onChange(id)}
            className={`h-9 px-4 rounded-full text-[13px] font-medium whitespace-nowrap flex items-center gap-2 transition-colors cursor-pointer ${
              active ? "bg-[var(--ink)] text-[var(--bg)]" : "text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)]"
            }`}
          >
            <Icon className="w-4 h-4" strokeWidth={1.75} />
            {label}
          </button>
        );
      })}
    </div>
  );
}

// ---------------------------------------------------------------------------------------------------------------
// W A S D keys in the bottom-right corner: hold to walk (W forward, S back, A and D sideways).
// In the 3D plan the same keys zoom (W/S) and rotate the model (A/D). Hidden in the sketch.
// ---------------------------------------------------------------------------------------------------------------

function KeyCap({ k, cap, label, control, className = "" }: { k: VirtualKey; cap: string; label: string; control: React.MutableRefObject<ViewportControl | null>; className?: string }) {
  const [down, setDown] = useState(false);
  const set = (v: boolean) => {
    setDown(v);
    control.current?.setKey(k, v);
  };
  return (
    <button
      type="button"
      aria-label={`${cap}: ${label}`}
      title={label}
      onPointerDown={(e) => {
        e.preventDefault();
        (e.currentTarget as HTMLButtonElement).setPointerCapture(e.pointerId);
        set(true);
      }}
      onPointerUp={() => set(false)}
      onPointerCancel={() => set(false)}
      onLostPointerCapture={() => down && set(false)}
      onKeyDown={(e) => {
        if ((e.key === "Enter" || e.key === " ") && !down) set(true);
      }}
      onKeyUp={(e) => {
        if (e.key === "Enter" || e.key === " ") set(false);
      }}
      onBlur={() => down && set(false)}
      onContextMenu={(e) => e.preventDefault()}
      className={`arch-keycap ${down ? "is-down" : ""} ${className}`}
    >
      {cap}
    </button>
  );
}

export function MoveKeys({ mode, control, panelOpen = false }: { mode: ViewMode; control: React.MutableRefObject<ViewportControl | null>; panelOpen?: boolean }) {
  if (mode === "sketch") return null;
  const walk = mode === "walk";
  return (
    <div role="group" aria-label="Controls" className={`arch-keys ${panelOpen ? "is-panel-open" : ""}`}>
      <KeyCap k="forward" cap="W" label={walk ? "Walk forward" : "Zoom in"} control={control} className="arch-key-w" />
      <KeyCap k="left" cap="A" label={walk ? "Step left" : "Rotate model left"} control={control} className="arch-key-a" />
      <KeyCap k="back" cap="S" label={walk ? "Step back" : "Zoom out"} control={control} className="arch-key-s" />
      <KeyCap k="right" cap="D" label={walk ? "Step right" : "Rotate model right"} control={control} className="arch-key-d" />
    </div>
  );
}

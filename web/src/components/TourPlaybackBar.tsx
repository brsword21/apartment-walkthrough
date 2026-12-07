import { Pause, Play, RotateCcw, Square } from "lucide-react";
import type { TourState } from "../types";

interface Props {
  tour: TourState;
  onTogglePause: () => void;
  onSpeedChange: (speed: number) => void;
  onSeek: (progress: number) => void;
  onReplay: () => void;
  onStop: () => void;
}

export function TourPlaybackBar({ tour, onTogglePause, onSpeedChange, onSeek, onReplay, onStop }: Props) {
  if (!tour.active) return null;

  return (
    <div className="fixed bottom-20 left-1/2 -translate-x-1/2 z-30 arch-panel rounded-full px-3.5 py-2 flex items-center gap-3 w-[min(560px,92vw)]">
      <button
        onClick={onTogglePause}
        className="w-7 h-7 rounded-full bg-[var(--ink)] text-[var(--bg)] flex items-center justify-center shrink-0 cursor-pointer hover:opacity-90"
        aria-label={tour.paused ? "Resume tour" : "Pause tour"}
      >
        {tour.paused ? <Play className="w-3.5 h-3.5 ml-0.5" /> : <Pause className="w-3.5 h-3.5" />}
      </button>

      <div className="flex-1 min-w-0">
        <div className="flex items-center justify-between text-[11px] mb-1">
          <span className="text-[var(--ink)] truncate font-medium">{tour.shotLabel || "Cinematic tour"}</span>
          <span className="text-[var(--ink-muted)] tabular">{Math.round(tour.progress * 100)}%</span>
        </div>
        <input
          type="range"
          min={0}
          max={1000}
          value={Math.round(tour.progress * 1000)}
          onChange={(e) => onSeek(Number(e.target.value) / 1000)}
          className="arch-range"
        />
      </div>

      <button
        onClick={() => onSpeedChange(tour.speed === 1 ? 1.5 : tour.speed === 1.5 ? 0.5 : 1)}
        className="text-[11px] font-medium text-[var(--ink-muted)] hover:text-[var(--ink)] tabular px-1.5 cursor-pointer"
      >
        {tour.speed}x
      </button>

      <button
        onClick={onReplay}
        className="w-7 h-7 rounded-full flex items-center justify-center text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer"
        aria-label="Restart tour"
      >
        <RotateCcw className="w-3.5 h-3.5" />
      </button>

      <button
        onClick={onStop}
        className="w-7 h-7 rounded-full flex items-center justify-center text-[var(--ink-muted)] hover:text-[var(--ink)] cursor-pointer"
        aria-label="Stop tour"
      >
        <Square className="w-3 h-3" />
      </button>
    </div>
  );
}

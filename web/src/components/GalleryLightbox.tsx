import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, X } from "lucide-react";
import type { GalleryItem } from "../types";

interface Props {
  open: boolean;
  items: GalleryItem[];
  onClose: () => void;
}

export function GalleryLightbox({ open, items, onClose }: Props) {
  const [idx, setIdx] = useState(0);

  useEffect(() => {
    setIdx(0);
  }, [items]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "ArrowRight") setIdx((i) => (i + 1) % Math.max(1, items.length));
      if (e.key === "ArrowLeft") setIdx((i) => (i - 1 + Math.max(1, items.length)) % Math.max(1, items.length));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, items.length, onClose]);

  if (!open) return null;
  const active = items[idx];

  return (
    <div className="fixed inset-0 z-50 bg-[var(--bg)]/95 flex flex-col">
      <div className="flex items-center justify-between px-6 py-4 border-b border-[var(--border)]">
        <div className="flex items-baseline gap-3">
          <span className="text-[13px] font-medium text-[var(--ink)]">
            {active ? active.label : "Stills"}
          </span>
          {items.length > 0 && (
            <span className="text-[12px] text-[var(--ink-muted)] tabular">
              {idx + 1} / {items.length}
            </span>
          )}
        </div>
        <button
          onClick={onClose}
          className="w-8 h-8 rounded-lg flex items-center justify-center text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)] cursor-pointer"
          aria-label="Close gallery"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      <div className="flex-1 relative flex items-center justify-center px-14 py-6 min-h-0">
        {active ? (
          <img
            src={active.url}
            alt={active.label}
            className="max-w-full max-h-full object-contain rounded-lg border border-[var(--border)]"
          />
        ) : (
          <p className="text-[13px] text-[var(--ink-muted)]">No stills for this apartment yet.</p>
        )}

        {items.length > 1 && (
          <>
            <button
              onClick={() => setIdx((i) => (i - 1 + items.length) % items.length)}
              className="absolute left-4 w-9 h-9 rounded-full arch-panel flex items-center justify-center text-[var(--ink)] hover:bg-[var(--surface-hover)] cursor-pointer"
              aria-label="Previous still"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>
            <button
              onClick={() => setIdx((i) => (i + 1) % items.length)}
              className="absolute right-4 w-9 h-9 rounded-full arch-panel flex items-center justify-center text-[var(--ink)] hover:bg-[var(--surface-hover)] cursor-pointer"
              aria-label="Next still"
            >
              <ChevronRight className="w-4 h-4" />
            </button>
          </>
        )}
      </div>

      {items.length > 1 && (
        <div className="flex items-center justify-center gap-2 px-6 pb-5 overflow-x-auto">
          {items.map((it, i) => (
            <button
              key={it.id}
              onClick={() => setIdx(i)}
              className={`h-11 w-20 rounded-md overflow-hidden border transition-all cursor-pointer shrink-0 ${
                i === idx ? "border-[var(--accent)] opacity-100" : "border-[var(--border)] opacity-55 hover:opacity-85"
              }`}
            >
              <img src={it.url} alt={it.label} className="w-full h-full object-cover" />
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

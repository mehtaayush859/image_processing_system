import { clsx } from "clsx";
import { useRef, useState, type DragEvent } from "react";

import { Button } from "./ui/Button";

/** Drag-and-drop or browse. The server checks every byte; `accept` only helps the picker. */
export function Dropzone({ onFiles, busy }: { onFiles: (files: File[]) => void; busy: boolean }) {
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);

  function drop(event: DragEvent) {
    event.preventDefault();
    setOver(false);
    const files = Array.from(event.dataTransfer.files);
    if (files.length) onFiles(files);
  }

  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => {
        setOver(false);
      }}
      onDrop={drop}
      className={clsx(
        "flex flex-col items-center gap-3 rounded-[var(--radius-card)] border-2 border-dashed px-6 py-8 text-center transition-colors",
        over ? "border-accent bg-accent-soft" : "border-line-strong bg-surface",
      )}
    >
      <p className="text-sm font-semibold">Drop images here</p>
      <p className="text-xs text-subtle">
        JPEG, PNG or WebP. Each one is scanned for hidden instructions before it's ready.
      </p>
      <Button variant="secondary" size="sm" busy={busy} onClick={() => input.current?.click()}>
        Browse files
      </Button>
      <input
        ref={input}
        type="file"
        accept="image/jpeg,image/png,image/webp"
        multiple
        hidden
        data-testid="file-input"
        onChange={(e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = ""; // the same file can be chosen again
          if (files.length) onFiles(files);
        }}
      />
    </div>
  );
}

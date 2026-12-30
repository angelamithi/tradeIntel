import { plain } from "./labels";

/** Solid up to what is known, striped up to what the score could still become. Always beside its numbers. */
export function ScoreBar({ score, best }: { score: string; best: string }) {
  const known = Number(score);
  const open = Math.max(Number(best) - known, 0);
  return (
    <div className="grid min-w-36 gap-1">
      <div className="flex items-baseline gap-2">
        <strong className="text-lg leading-none tabular-nums">{plain(score)}</strong>
        <span className="text-sm text-muted">{open > 0 ? `of 100, up to ${plain(best)} possible` : "of 100"}</span>
      </div>
      <div className="flex h-2.5 gap-0.5 overflow-hidden rounded-r bg-mist" aria-hidden>
        <span className="rounded-r bg-teal" style={{ width: `${known}%` }} />
        <span
          className="rounded-r"
          style={{
            width: `${open}%`,
            backgroundImage: "repeating-linear-gradient(135deg, var(--color-teal) 0 1.5px, var(--color-teal-tint) 1.5px 5px)",
          }}
        />
      </div>
    </div>
  );
}

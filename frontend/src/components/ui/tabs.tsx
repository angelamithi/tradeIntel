import { useSearchParams } from "react-router";
import { cn } from "../utils";

export function useTab<T extends string>(tabs: Record<T, string>, first: NoInfer<T>): [T, (tab: T) => void] {
  const [params, setParams] = useSearchParams();
  const requested = params.get("tab") as T | null;
  return [requested && requested in tabs ? requested : first, (tab) => setParams({ tab }, { replace: true })];
}

export function Tabs<T extends string>({
  label,
  tabs,
  current,
  onChange,
}: {
  label: string;
  tabs: Partial<Record<T, string>>;
  current: T;
  onChange: (tab: T) => void;
}) {
  return (
    <nav aria-label={label} className="mb-5 flex gap-6 overflow-x-auto border-b">
      {(Object.entries(tabs) as [T, string][]).map(([id, text]) => (
        <button
          key={id}
          type="button"
          aria-current={current === id ? "page" : undefined}
          onClick={() => onChange(id)}
          className={cn(
            "min-h-11 cursor-pointer border-b-3 border-transparent font-medium whitespace-nowrap text-muted hover:text-ink",
            current === id && "border-teal text-ink",
          )}
        >
          {text}
        </button>
      ))}
    </nav>
  );
}

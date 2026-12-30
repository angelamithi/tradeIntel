import { LANGUAGES } from "./labels";

/** To read out, or to show, before a name or number is written down. */
export function NoticeText({ notices }: { notices?: { language: keyof typeof LANGUAGES; text: string }[] }) {
  if (!notices?.length) return null;
  return (
    <details className="rounded-md bg-mist px-3 py-2">
      <summary className="cursor-pointer font-medium">What to tell them</summary>
      {notices.map((n) => (
        <div key={n.language} className="mt-2">
          <p className="text-sm text-muted">{LANGUAGES[n.language]}</p>
          <p lang={n.language} className="whitespace-pre-line">
            {n.text}
          </p>
        </div>
      ))}
    </details>
  );
}

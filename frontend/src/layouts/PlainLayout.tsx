import type { ReactNode } from "react";

export function Wordmark() {
  return (
    <span className="inline-flex items-center gap-2.5 text-lg font-bold tracking-tight">
      <img src="/icon.svg" alt="" className="size-8 rounded-md ring-1 ring-white/25" />
      TradeIntel
    </span>
  );
}

/** Pages outside the workspace: sign-in, invitations and errors. */
export function PlainLayout({ title, intro, children }: { title: string; intro?: ReactNode; children: ReactNode }) {
  return (
    <div className="min-h-dvh md:grid md:grid-cols-[minmax(16rem,2fr)_3fr]">
      <div className="on-navy flex flex-col justify-between bg-navy px-6 py-5 text-white md:p-10">
        <Wordmark />
        <p className="hidden max-w-[24ch] text-3xl leading-tight font-semibold md:block">
          From market survey to paid invoice, in one place.
        </p>
      </div>
      <main className="px-6 py-8 md:flex md:items-center md:px-14">
        <div className="w-full max-w-md">
          <h1 className="text-[1.75rem] leading-tight">{title}</h1>
          {intro && <div className="mt-2 text-muted">{intro}</div>}
          <div className="mt-6">{children}</div>
        </div>
      </main>
    </div>
  );
}

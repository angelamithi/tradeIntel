import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useScope } from "@/security/session";
import { api, call } from "@/services/api";

function useObjectUrl(blob: Blob | undefined): string | undefined {
  const [url, setUrl] = useState<string>();
  useEffect(() => {
    if (!blob) return;
    const next = URL.createObjectURL(blob);
    // The URL is a resource that must be released, so it cannot be computed while rendering.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [blob]);
  return url;
}

export function LocalPhoto({ bytes, alt }: { bytes: Uint8Array<ArrayBuffer>; alt: string }) {
  const [blob] = useState(() => new Blob([bytes], { type: "image/jpeg" }));
  const url = useObjectUrl(blob);
  return url ? <img src={url} alt={alt} className="aspect-square w-full rounded-md object-cover" /> : null;
}

/** Loaded through the API client, because the native app has to send a token and photos have no public address. */
export function ServerPhoto({ id, alt, full }: { id: string; alt: string; full?: boolean }) {
  const scope = useScope();
  const size = full ? "full" : "thumbnail";
  const { data } = useQuery({
    queryKey: scope("photo", id, size),
    queryFn: async () =>
      (await call(
        api.GET("/api/v1/photos/{photo_id}", { params: { path: { photo_id: id }, query: { size } }, parseAs: "blob" }),
      )) as unknown as Blob,
    staleTime: Infinity,
    gcTime: 60_000,
  });
  const url = useObjectUrl(data);
  const shape = full ? "max-h-[70dvh] w-full object-contain" : "aspect-square w-full object-cover";
  return url ? <img src={url} alt={alt} className={`rounded-md ${shape}`} /> : <div className={`${shape} rounded-md bg-mist`} />;
}

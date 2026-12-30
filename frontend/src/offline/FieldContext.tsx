import { useQueryClient } from "@tanstack/react-query";
import { type ReactNode, createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { sessionQuery } from "@/security/session";
import { api, call } from "@/services/api";
import { getStore } from "./store";
import { type SyncResult, syncDrafts } from "./sync";
import type { Draft, FieldData, OfflineProfile, Owner } from "./types";

interface Field {
  profile: Omit<OfflineProfile, "savedAt">;
  online: boolean;
  drafts: Draft[] | undefined;
  data: FieldData | undefined;
  syncing: boolean;
  last: SyncResult | undefined;
  reload: () => Promise<void>;
  sync: (announce?: boolean) => Promise<void>;
}

const Context = createContext<Field | null>(null);
export function useField(): Field {
  const value = useContext(Context);
  if (!value) throw new Error("useField needs FieldProvider");
  return value;
}

export function useOnline(): boolean {
  const [online, setOnline] = useState(() => navigator.onLine);
  useEffect(() => {
    const update = () => setOnline(navigator.onLine);
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);
  return online;
}

const dataKey = (o: Owner) => `field-data/${o.userId}/${o.tenantId}`;

/** `signedIn` is false while the app runs from the stored profile without having reached the server. */
export function FieldProvider({
  profile,
  signedIn,
  children,
}: {
  profile: Omit<OfflineProfile, "savedAt">;
  signedIn: boolean;
  children: ReactNode;
}) {
  const client = useQueryClient();
  const online = useOnline();
  const [drafts, setDrafts] = useState<Draft[]>();
  const [data, setData] = useState<FieldData>();
  const [syncing, setSyncing] = useState(false);
  const [last, setLast] = useState<SyncResult>();
  const { userId, tenantId } = profile;
  const owner = useMemo(() => ({ userId, tenantId }), [userId, tenantId]);
  const busy = useRef(false);

  const reload = useCallback(async () => setDrafts(await (await getStore()).listDrafts(owner)), [owner]);

  const sync = useCallback(
    async (announce = false) => {
      if (busy.current) return;
      busy.current = true;
      setSyncing(true);
      try {
        // Confirms that this browser is still signed in as the same person before anything is sent.
        const me = signedIn ? undefined : await client.fetchQuery({ ...sessionQuery, staleTime: 0 });
        if (me !== undefined && (me?.user.id !== owner.userId || me.active_tenant?.id !== owner.tenantId)) {
          setLast({ sent: 0, failed: 0, waiting: 0, stopped: "denied" });
          return;
        }
        const result = await syncDrafts(await getStore(), owner);
        setLast(result);
        if (result.sent > 0) {
          await client.invalidateQueries({ queryKey: ["scope"] });
          toast.success(result.sent === 1 ? "Survey sent" : `${result.sent} surveys sent`);
        } else if (announce && result.stopped === "offline") toast("No connection. The survey stays on this device.");
      } catch {
        setLast({ sent: 0, failed: 0, waiting: 0, stopped: "offline" });
        if (announce) toast("No connection. The survey stays on this device.");
      } finally {
        busy.current = false;
        setSyncing(false);
        await reload();
      }
    },
    [client, owner, reload, signedIn],
  );

  useEffect(() => {
    let current = true;
    void (async () => {
      const store = await getStore();
      const [stored, list] = [await store.getMeta<FieldData>(dataKey(owner)), await store.listDrafts(owner)];
      if (!current) return;
      setData((d) => d ?? stored);
      setDrafts(list);
    })();
    return () => {
      current = false;
    };
  }, [owner]);

  // Refresh what is needed offline whenever there is a connection, and send what is waiting.
  useEffect(() => {
    if (!online) return;
    let current = true;
    void (async () => {
      try {
        const fresh = await call(api.GET("/api/v1/field-data"));
        await (await getStore()).setMeta(dataKey(owner), fresh);
        if (current) setData(fresh);
      } catch {
        // The stored copy stays in use.
      }
      if (current) await sync();
    })();
    const timer = setInterval(() => void sync(), 60_000);
    return () => {
      current = false;
      clearInterval(timer);
    };
  }, [online, owner, sync]);

  const value = useMemo(
    () => ({ profile, online, drafts, data, syncing, last, reload, sync }),
    [profile, online, drafts, data, syncing, last, reload, sync],
  );
  return <Context value={value}>{children}</Context>;
}

import { Download, Share2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { errorMessage } from "@/services/errors";
import { Button } from "./ui/button";

/** Phones and some desktops can hand a file to WhatsApp, mail and others. Asked with an empty PDF. */
const canShare = () => {
  try {
    return !!navigator.canShare?.({ files: [new File([], "a.pdf", { type: "application/pdf" })] });
  } catch {
    return false;
  }
};

/** A document made by the server when somebody asks. `load` runs with the rights of the person each time. */
export function Paper({ name, label, load }: { name: string; label: string; load: () => Promise<unknown> }) {
  const [busy, setBusy] = useState(false);
  async function run(share: boolean) {
    setBusy(true);
    try {
      const blob = (await load()) as Blob;
      const file = new File([blob], `${name}.pdf`, { type: "application/pdf" });
      if (share) await navigator.share({ files: [file], title: name });
      else {
        const url = URL.createObjectURL(file);
        Object.assign(document.createElement("a"), { href: url, download: file.name }).click();
        setTimeout(() => URL.revokeObjectURL(url), 10_000);
      }
    } catch (error) {
      // Closing the share sheet is no failure.
      if (!(error instanceof DOMException && error.name === "AbortError")) toast.error(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }
  return (
    <span className="inline-flex gap-2">
      <Button variant="secondary" pending={busy} onClick={() => run(false)}>
        <Download aria-hidden /> {label}
      </Button>
      {canShare() && (
        <Button variant="secondary" pending={busy} onClick={() => run(true)} aria-label={`Share ${label}`}>
          <Share2 aria-hidden /> Share
        </Button>
      )}
    </span>
  );
}

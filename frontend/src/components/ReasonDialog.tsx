import { useState } from "react";
import { Button } from "./ui/button";
import { Dialog } from "./ui/dialog";
import { Field, FormError, Textarea } from "./ui/form";

/** Asks why before something that others will want to understand later. */
export function ReasonDialog({
  open,
  onClose,
  title,
  description,
  confirm,
  danger,
  optional,
  action,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: string;
  confirm: string;
  danger?: boolean;
  optional?: boolean;
  action: {
    mutate: (reason: string) => void;
    isPending: boolean;
    error: unknown;
  };
}) {
  const [reason, setReason] = useState("");
  return (
    <Dialog open={open} onOpenChange={onClose} title={title} description={description}>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          action.mutate(reason);
        }}
      >
        <Field label={optional ? "Note (optional)" : "Reason"}>
          <Textarea
            required={!optional}
            minLength={optional ? 0 : 3}
            maxLength={500}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
        </Field>
        <FormError error={action.error} />
        <Button
          type="submit"
          variant={danger ? "danger" : "primary"}
          className="justify-self-start"
          pending={action.isPending}
        >
          {confirm}
        </Button>
      </form>
    </Dialog>
  );
}

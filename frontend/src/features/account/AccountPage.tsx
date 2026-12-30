import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { QRCodeSVG } from "qrcode.react";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, applyFieldErrors } from "@/components/ui/form";
import { Badge, PageHeader, QueryState } from "@/components/ui/page";
import { formatDateTime } from "@/components/utils";
import { PASSWORD_HINT, newPassword, required } from "@/features/auth/schemas";
import { useMe, useResetSession, useScope } from "@/security/session";
import { api, call } from "@/services/api";
import { errorMessage } from "@/services/errors";

export default function AccountPage() {
  const me = useMe();
  return (
    <>
      <PageHeader title="Your account" description={`${me.user.full_name}, ${me.user.email}`} />
      <div className="grid max-w-2xl gap-10">
        <TwoStep />
        <Password />
        <Sessions />
      </div>
    </>
  );
}

function TwoStep() {
  const me = useMe();
  const [dialog, setDialog] = useState<"on" | "off">();
  const needed = me.tenant_blocked === "mfa_required" || (me.is_platform_admin && !me.mfa_verified);
  return (
    <section>
      <h2 className="mb-2 text-lg">
        Two-step sign-in{" "}
        {me.user.mfa_enabled ? <Badge tone="good">On</Badge> : <Badge tone={needed ? "warn" : "plain"}>Off</Badge>}
      </h2>
      {needed && !me.user.mfa_enabled && (
        <p role="status" className="mb-3 rounded-md bg-amber-tint px-4 py-3 text-amber">
          Your role can change sensitive settings, so you need to turn this on before you can continue.
        </p>
      )}
      <p className="mb-4 text-muted">Signing in then needs your password and a code from an app on your phone.</p>
      {me.user.mfa_enabled ? (
        <Button variant="secondary" onClick={() => setDialog("off")}>
          Turn off
        </Button>
      ) : (
        <Button onClick={() => setDialog("on")}>Turn on</Button>
      )}
      <Dialog
        open={!!dialog}
        onOpenChange={() => setDialog(undefined)}
        title={dialog === "off" ? "Turn off two-step sign-in" : "Turn on two-step sign-in"}
      >
        {dialog === "on" && <Enrol onDone={() => setDialog(undefined)} />}
        {dialog === "off" && <TurnOff onDone={() => setDialog(undefined)} />}
      </Dialog>
    </section>
  );
}

function Enrol({ onDone }: { onDone: () => void }) {
  const reset = useResetSession();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const start = useMutation({
    mutationFn: () => call(api.POST("/api/v1/auth/mfa/enrol", { body: { password } })),
  });
  const confirm = useMutation({
    mutationFn: () => call(api.POST("/api/v1/auth/mfa/confirm", { body: { code } })),
    onError: () => setCode(""),
  });

  if (confirm.data) {
    const codes = confirm.data.recovery_codes;
    return (
      <div className="grid gap-4">
        <p>
          Save these recovery codes somewhere safe. Each works once if you lose your phone. They are not shown again.
        </p>
        <ul className="grid grid-cols-2 gap-x-6 gap-y-1 rounded-md bg-mist p-4 font-semibold tabular-nums">
          {codes.map((c) => (
            <li key={c}>{c}</li>
          ))}
        </ul>
        <div className="flex flex-wrap gap-3">
          <Button
            onClick={async () => {
              await reset();
              onDone();
            }}
          >
            I have saved them
          </Button>
          <Button
            variant="secondary"
            onClick={() =>
              navigator.clipboard.writeText(codes.join("\n")).then(
                () => toast.success("Codes copied"),
                () => toast.error("Copying is blocked. Select the codes and copy them."),
              )
            }
          >
            Copy codes
          </Button>
        </div>
      </div>
    );
  }
  if (start.data) {
    return (
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          confirm.mutate();
        }}
      >
        <p>Scan this with an authenticator app, then enter the 6-digit code it shows.</p>
        <QRCodeSVG value={start.data.otpauth_uri} size={176} title="QR code for your authenticator app" />
        <details>
          <summary className="cursor-pointer text-teal">I cannot scan it</summary>
          <p className="mt-2">
            Enter this key in the app: <strong className="break-all">{start.data.secret}</strong>
          </p>
        </details>
        <Field label="Code">
          <Input
            required
            pattern="\d{6}"
            maxLength={6}
            inputMode="numeric"
            autoComplete="one-time-code"
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
        </Field>
        <FormError error={confirm.error} />
        <Button type="submit" pending={confirm.isPending}>
          Turn on
        </Button>
      </form>
    );
  }
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        start.mutate();
      }}
    >
      <Field label="Your password" hint="To confirm that it is you">
        <Input
          type="password"
          required
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </Field>
      <FormError error={start.error} />
      <Button type="submit" pending={start.isPending}>
        Continue
      </Button>
    </form>
  );
}

function TurnOff({ onDone }: { onDone: () => void }) {
  const reset = useResetSession();
  const [password, setPassword] = useState("");
  const off = useMutation({
    mutationFn: () => call(api.POST("/api/v1/auth/mfa/disable", { body: { password } })),
    onSuccess: async () => {
      await reset();
      toast.success("Two-step sign-in is off");
      onDone();
    },
  });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        off.mutate();
      }}
    >
      <p>If your role needs two-step sign-in, you lose access until you turn it on again.</p>
      <Field label="Your password">
        <Input
          type="password"
          required
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </Field>
      <FormError error={off.error} />
      <Button type="submit" variant="danger" pending={off.isPending}>
        Turn off
      </Button>
    </form>
  );
}

const passwordSchema = z.object({ current_password: required("Enter your current password"), new_password: newPassword });

function Password() {
  const form = useForm({
    resolver: zodResolver(passwordSchema),
    defaultValues: { current_password: "", new_password: "" },
  });
  const change = useMutation({
    mutationFn: (body: z.output<typeof passwordSchema>) => call(api.POST("/api/v1/auth/password/change", { body })),
    onSuccess: () => {
      form.reset();
      toast.success("Password changed. Other devices were signed out.");
    },
    onError: (e) => applyFieldErrors(e, ["new_password"], form.setError),
  });
  const { errors } = form.formState;
  return (
    <section>
      <h2 className="mb-3 text-lg">Password</h2>
      <form noValidate className="grid max-w-md gap-4" onSubmit={form.handleSubmit((v) => change.mutate(v))}>
        <Field label="Current password" error={errors.current_password?.message}>
          <Input type="password" autoComplete="current-password" {...form.register("current_password")} />
        </Field>
        <Field label="New password" hint={PASSWORD_HINT} error={errors.new_password?.message}>
          <Input type="password" autoComplete="new-password" {...form.register("new_password")} />
        </Field>
        {!errors.new_password && <FormError error={change.error} />}
        <Button type="submit" className="justify-self-start" pending={change.isPending}>
          Change password
        </Button>
      </form>
    </section>
  );
}

function Sessions() {
  const scope = useScope();
  const client = useQueryClient();
  const query = useQuery({ queryKey: scope("sessions"), queryFn: () => call(api.GET("/api/v1/auth/sessions")) });
  const revoke = useMutation({
    mutationFn: async (id?: string) => {
      if (id) await call(api.POST("/api/v1/auth/sessions/{session_id}/revoke", { params: { path: { session_id: id } } }));
      else await call(api.POST("/api/v1/auth/sessions/revoke-others"));
    },
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: scope("sessions") });
      toast.success("Signed out there");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const sessions = query.data ?? [];
  return (
    <section>
      <h2 className="mb-2 text-lg">Where you are signed in</h2>
      <QueryState query={query}>
        <ul className="mb-4 border-t">
          {sessions.map((s) => (
            <li key={s.id} className="flex flex-wrap items-center justify-between gap-x-6 gap-y-1 border-b py-3">
              <div className="min-w-0">
                <p className="font-medium">
                  {deviceName(s.user_agent)} {s.current && <Badge tone="good">This device</Badge>}
                </p>
                <p className="text-sm text-muted">
                  {s.ip_address}, last used {formatDateTime(s.last_seen_at)}
                </p>
              </div>
              {!s.current && (
                <Button variant="link" disabled={revoke.isPending} onClick={() => revoke.mutate(s.id)}>
                  Sign out
                </Button>
              )}
            </li>
          ))}
        </ul>
        {sessions.length > 1 && (
          <Button variant="secondary" pending={revoke.isPending} onClick={() => revoke.mutate(undefined)}>
            Sign out everywhere else
          </Button>
        )}
      </QueryState>
    </section>
  );
}

function deviceName(ua: string): string {
  const browser = /Edg\//.test(ua)
    ? "Edge"
    : /Firefox\//.test(ua)
      ? "Firefox"
      : /Chrome\//.test(ua)
        ? "Chrome"
        : /Safari\//.test(ua)
          ? "Safari"
          : "Unknown browser";
  const system = /Android/.test(ua)
    ? "Android"
    : /iPhone|iPad/.test(ua)
      ? "iOS"
      : /Windows/.test(ua)
        ? "Windows"
        : /Mac OS/.test(ua)
          ? "macOS"
          : /Linux/.test(ua)
            ? "Linux"
            : "";
  return system ? `${browser} on ${system}` : browser;
}

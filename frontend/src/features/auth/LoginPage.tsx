import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link, Navigate, useLocation, useNavigate } from "react-router";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input } from "@/components/ui/form";
import { PlainLayout } from "@/layouts/PlainLayout";
import { sessionQuery, useResetSession } from "@/security/session";
import { api, call } from "@/services/api";
import { ApiError } from "@/services/errors";
import { email, required } from "./schemas";

const schema = z.object({ email, password: required("Enter your password") });

/** Where to go after sign-in. Only paths inside the application are accepted. */
function returnPath(state: unknown): string {
  const from = (state as { from?: unknown } | null)?.from;
  return typeof from === "string" && /^\/(?![/\\])/.test(from) ? from : "/";
}

export default function LoginPage() {
  const [mfaToken, setMfaToken] = useState<string>();
  const session = useQuery(sessionQuery);
  const reset = useResetSession();
  const navigate = useNavigate();
  const target = returnPath(useLocation().state);

  if (session.data) return <Navigate to={target} replace />;

  async function finish() {
    await reset();
    await navigate(target, { replace: true });
  }
  return mfaToken ? (
    <CodeStep token={mfaToken} onDone={finish} onRestart={() => setMfaToken(undefined)} />
  ) : (
    <PasswordStep onDone={finish} onMfa={setMfaToken} />
  );
}

function PasswordStep({ onDone, onMfa }: { onDone: () => Promise<void>; onMfa: (token: string) => void }) {
  const navigate = useNavigate();
  const form = useForm({ resolver: zodResolver(schema), defaultValues: { email: "", password: "" } });
  const login = useMutation({
    mutationFn: (body: z.output<typeof schema>) => call(api.POST("/api/v1/auth/login", { body })),
    onSuccess: (r, { password }) => {
      // A temporary password works once, to choose a real one. The join page reads it like the token of a link.
      if (r.status === "join") return navigate(`/accept-invitation#token=${password}`);
      return r.status === "mfa_required" && r.mfa_token ? onMfa(r.mfa_token) : onDone();
    },
  });
  return (
    <PlainLayout title="Sign in">
      <form noValidate className="grid gap-4" onSubmit={form.handleSubmit((v) => login.mutate(v))}>
        <Field label="Email" error={form.formState.errors.email?.message}>
          <Input type="email" autoComplete="username" autoFocus {...form.register("email")} />
        </Field>
        <Field label="Password" error={form.formState.errors.password?.message}>
          <Input type="password" autoComplete="current-password" {...form.register("password")} />
        </Field>
        <FormError error={login.error} />
        <Button type="submit" pending={login.isPending}>
          Sign in
        </Button>
        <Link to="/forgot-password" className="text-teal underline underline-offset-3">
          Forgot your password?
        </Link>
      </form>
    </PlainLayout>
  );
}

function CodeStep({
  token,
  onDone,
  onRestart,
}: {
  token: string;
  onDone: () => Promise<void>;
  onRestart: () => void;
}) {
  const [recovery, setRecovery] = useState(false);
  const [code, setCode] = useState("");
  const verify = useMutation({
    mutationFn: () =>
      call(api.POST("/api/v1/auth/mfa/verify", { body: { mfa_token: token, code: code.replace(/\s/g, "") } })),
    onSuccess: onDone,
    onError: (error) => {
      setCode("");
      if (error instanceof ApiError && error.code === "mfa_challenge_expired") onRestart();
    },
  });
  return (
    <PlainLayout
      title="Enter your code"
      intro={recovery ? "Use one of the recovery codes you saved." : "Open your authenticator app for the 6-digit code."}
    >
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          verify.mutate();
        }}
      >
        <Field label={recovery ? "Recovery code" : "Authenticator code"}>
          <Input
            key={String(recovery)}
            autoFocus
            required
            minLength={6}
            inputMode={recovery ? "text" : "numeric"}
            autoComplete="one-time-code"
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
        </Field>
        <FormError error={verify.error} />
        <Button type="submit" pending={verify.isPending}>
          Verify
        </Button>
        <div className="flex flex-wrap gap-x-5 gap-y-2">
          <Button
            variant="link"
            onClick={() => {
              setRecovery(!recovery);
              setCode("");
            }}
          >
            {recovery ? "Use the authenticator app" : "Use a recovery code"}
          </Button>
          <Button variant="link" onClick={onRestart}>
            Start again
          </Button>
        </div>
      </form>
    </PlainLayout>
  );
}

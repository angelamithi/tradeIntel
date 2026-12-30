import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { Link, useNavigate } from "react-router";
import { toast } from "sonner";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input, applyFieldErrors } from "@/components/ui/form";
import { PlainLayout } from "@/layouts/PlainLayout";
import { useResetSession } from "@/security/session";
import { api, call } from "@/services/api";
import { PASSWORD_HINT, newPassword } from "./schemas";
import { useLinkToken } from "./useLinkToken";

const schema = z.object({ password: newPassword });

export default function ResetPasswordPage() {
  const token = useLinkToken();
  const navigate = useNavigate();
  const resetSession = useResetSession();
  const form = useForm({ resolver: zodResolver(schema), defaultValues: { password: "" } });
  const reset = useMutation({
    mutationFn: ({ password }: z.output<typeof schema>) =>
      call(api.POST("/api/v1/auth/password/reset", { body: { token, password } })),
    onSuccess: async () => {
      toast.success("Password changed. Sign in with the new one.");
      await resetSession();
      await navigate("/login", { replace: true });
    },
    onError: (e) => applyFieldErrors(e, ["password"], form.setError),
  });
  if (!token) {
    return (
      <PlainLayout title="This link is incomplete">
        <p className="mb-5">Open the link from your email again, or ask for a new one.</p>
        <Button asChild>
          <Link to="/forgot-password">Ask for a new link</Link>
        </Button>
      </PlainLayout>
    );
  }
  const fieldError = form.formState.errors.password?.message;
  return (
    <PlainLayout title="Choose a new password" intro="This signs you out on every device.">
      <form noValidate className="grid gap-4" onSubmit={form.handleSubmit((v) => reset.mutate(v))}>
        <Field label="New password" hint={PASSWORD_HINT} error={fieldError}>
          <Input type="password" autoComplete="new-password" autoFocus {...form.register("password")} />
        </Field>
        {!fieldError && <FormError error={reset.error} />}
        <Button type="submit" pending={reset.isPending}>
          Change password
        </Button>
      </form>
    </PlainLayout>
  );
}

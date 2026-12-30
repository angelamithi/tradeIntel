import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { Link } from "react-router";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input } from "@/components/ui/form";
import { PlainLayout } from "@/layouts/PlainLayout";
import { api, call } from "@/services/api";
import { email } from "./schemas";

const schema = z.object({ email });

export default function ForgotPasswordPage() {
  const form = useForm({ resolver: zodResolver(schema), defaultValues: { email: "" } });
  const request = useMutation({
    mutationFn: (body: z.output<typeof schema>) => call(api.POST("/api/v1/auth/password/forgot", { body })),
  });
  if (request.isSuccess) {
    return (
      <PlainLayout title="Check your email">
        <p className="mb-5">
          If that address has an account, a link to choose a new password is on its way. It works for 30 minutes.
        </p>
        <Button asChild variant="secondary">
          <Link to="/login">Back to sign in</Link>
        </Button>
      </PlainLayout>
    );
  }
  return (
    <PlainLayout title="Reset your password" intro="We will email you a link.">
      <form noValidate className="grid gap-4" onSubmit={form.handleSubmit((v) => request.mutate(v))}>
        <Field label="Email" error={form.formState.errors.email?.message}>
          <Input type="email" autoComplete="username" autoFocus {...form.register("email")} />
        </Field>
        <FormError error={request.error} />
        <Button type="submit" pending={request.isPending}>
          Email me a link
        </Button>
        <Link to="/login" className="text-teal underline underline-offset-3">
          Back to sign in
        </Link>
      </form>
    </PlainLayout>
  );
}

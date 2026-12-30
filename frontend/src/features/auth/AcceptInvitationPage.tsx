import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { Link, useNavigate } from "react-router";
import { toast } from "sonner";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input, applyFieldErrors } from "@/components/ui/form";
import { PlainLayout } from "@/layouts/PlainLayout";
import { sessionQuery, useResetSession } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";
import { errorMessage } from "@/services/errors";
import { PASSWORD_HINT, newPassword } from "./schemas";
import { useLinkToken } from "./useLinkToken";

const schema = z.object({
  full_name: z.string().trim().min(2, "Enter your name").max(120, "Use a shorter name"),
  password: newPassword,
});
type Details = z.output<typeof schema>;

export default function AcceptInvitationPage() {
  const token = useLinkToken();
  const session = useQuery(sessionQuery);
  const invitation = useQuery({
    queryKey: ["invitation-link", token],
    queryFn: () => call(api.POST("/api/v1/auth/invitations/inspect", { body: { token } })),
    enabled: token.length >= 20,
    retry: false,
    staleTime: Infinity,
  });
  if (token.length < 20 || invitation.error) {
    return (
      <PlainLayout title="This invitation cannot be used">
        <p>
          {invitation.error ? errorMessage(invitation.error) : "The link is incomplete."} Ask the person who invited
          you to send it again.
        </p>
      </PlainLayout>
    );
  }
  if (!invitation.data || session.isPending) return null;
  const signedInAs = session.data?.user.email;
  return invitation.data.account_exists ? (
    <JoinWithAccount token={token} invitation={invitation.data} signedInAs={signedInAs} />
  ) : (
    <CreateAccount token={token} invitation={invitation.data} />
  );
}

type Invitation = Schemas["InvitationInspectOut"];

const Intro = ({ invitation }: { invitation: Invitation }) => (
  <>
    You are joining as {invitation.roles.join(", ").toLowerCase()} with {invitation.email}.
  </>
);

function CreateAccount({ token, invitation }: { token: string; invitation: Invitation }) {
  const navigate = useNavigate();
  const form = useForm({ resolver: zodResolver(schema), defaultValues: { full_name: "", password: "" } });
  const accept = useMutation({
    mutationFn: (v: Details) => call(api.POST("/api/v1/auth/invitations/accept", { body: { token, ...v } })),
    onSuccess: async () => {
      toast.success(`You joined ${invitation.tenant_name}. Sign in to start.`);
      await navigate("/login", { replace: true });
    },
    onError: (e) => applyFieldErrors(e, ["full_name", "password"], form.setError),
  });
  const { errors } = form.formState;
  return (
    <PlainLayout title={`Join ${invitation.tenant_name}`} intro={<Intro invitation={invitation} />}>
      <form noValidate className="grid gap-4" onSubmit={form.handleSubmit((v) => accept.mutate(v))}>
        <Field label="Your name" error={errors.full_name?.message}>
          <Input autoComplete="name" autoFocus {...form.register("full_name")} />
        </Field>
        <Field label="Choose a password" hint={PASSWORD_HINT} error={errors.password?.message}>
          <Input type="password" autoComplete="new-password" {...form.register("password")} />
        </Field>
        {!errors.password && !errors.full_name && <FormError error={accept.error} />}
        <Button type="submit" pending={accept.isPending}>
          Create account and join
        </Button>
      </form>
    </PlainLayout>
  );
}

function JoinWithAccount({
  token,
  invitation,
  signedInAs,
}: {
  token: string;
  invitation: Invitation;
  signedInAs?: string;
}) {
  const reset = useResetSession();
  const navigate = useNavigate();
  const accept = useMutation({
    mutationFn: () => call(api.POST("/api/v1/auth/invitations/accept", { body: { token } })),
    onSuccess: async () => {
      toast.success(`You joined ${invitation.tenant_name}`);
      await reset();
      await navigate("/organisations", { replace: true });
    },
  });
  if (signedInAs !== invitation.email) {
    return (
      <PlainLayout title={`Join ${invitation.tenant_name}`} intro={<Intro invitation={invitation} />}>
        <p className="mb-5">
          {signedInAs
            ? `You are signed in as ${signedInAs}. Sign out first, then come back the same way.`
            : `${invitation.email} already has an account. Sign in with your own password to join.`}
        </p>
        <Button asChild>
          <Link
            to={signedInAs ? "/account" : "/login"}
            state={signedInAs ? undefined : { from: `/accept-invitation#token=${token}` }}
          >
            {signedInAs ? "Go to your account" : "Sign in"}
          </Link>
        </Button>
      </PlainLayout>
    );
  }
  return (
    <PlainLayout title={`Join ${invitation.tenant_name}`} intro={<Intro invitation={invitation} />}>
      <div className="grid gap-4">
        <FormError error={accept.error} />
        <Button pending={accept.isPending} onClick={() => accept.mutate()}>
          Join {invitation.tenant_name}
        </Button>
      </div>
    </PlainLayout>
  );
}

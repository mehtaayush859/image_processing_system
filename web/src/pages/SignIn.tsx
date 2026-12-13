import { useState, type SyntheticEvent } from "react";
import { Navigate, useSearchParams } from "react-router";

import { useMe, useRequestLink } from "@/api/hooks";
import { AuthLayout } from "@/components/AuthLayout";
import { ErrorAlert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Field";
import { safeNext } from "@/lib/format";

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function SignIn() {
  const [params] = useSearchParams();
  const me = useMe();
  const request = useRequestLink();
  const [email, setEmail] = useState("");
  const [touched, setTouched] = useState(false);
  const [sentTo, setSentTo] = useState<string | null>(null);

  if (me.data) return <Navigate to={safeNext(params.get("next"))} replace />;

  const trimmed = email.trim();
  const invalid = touched && !EMAIL.test(trimmed) ? "Enter a valid email address" : null;

  function submit(event: SyntheticEvent) {
    event.preventDefault();
    setTouched(true);
    if (!EMAIL.test(trimmed)) return;
    request.mutate(trimmed, {
      onSuccess: () => {
        setSentTo(trimmed);
      },
    });
  }

  if (sentTo) {
    return (
      <AuthLayout>
        <h1 className="text-xl font-bold">Check your email</h1>
        <p className="mt-2 text-sm text-muted">
          If <span className="font-semibold text-ink">{sentTo}</span> can sign in, a link is on its
          way. It works once and expires in 15 minutes.
        </p>
        <div className="mt-6 flex flex-col gap-2">
          <Button variant="secondary" busy={me.isFetching} onClick={() => void me.refetch()}>
            I've opened the link
          </Button>
          <Button
            variant="ghost"
            onClick={() => {
              setSentTo(null);
              request.reset();
            }}
          >
            Use a different email
          </Button>
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout>
      <h1 className="text-xl font-bold">Sign in</h1>
      <p className="mt-1 text-sm text-muted">
        We'll email you a sign-in link. No password needed; new here? The link creates your account.
      </p>
      <form noValidate onSubmit={submit} className="mt-6 flex flex-col gap-4">
        <Input
          label="Email"
          type="email"
          name="email"
          autoComplete="email"
          inputMode="email"
          maxLength={254}
          required
          value={email}
          error={invalid}
          onChange={(e) => {
            setEmail(e.target.value);
          }}
          onBlur={() => {
            setTouched(true);
          }}
        />
        {request.isError && <ErrorAlert error={request.error} />}
        <Button type="submit" busy={request.isPending}>
          Email me a link
        </Button>
      </form>
    </AuthLayout>
  );
}

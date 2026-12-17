import { useState, type ReactNode, type SyntheticEvent } from "react";

import { useAuthConfig, useMe, useRequestLink } from "@/api/hooks";
import { sentDescription } from "@/lib/signup";

import { ErrorAlert } from "./ui/Alert";
import { Button } from "./ui/Button";
import { Input } from "./ui/Field";

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export interface MagicLinkFormProps {
  /** Heading of the request step; the sent step is always titled "Check your email". */
  title: string;
  description: ReactNode;
  /** `h1` on the sign-in page; `h2` where the page already has its own `h1`. */
  headingLevel?: "h1" | "h2";
}

/**
 * Ask for a one-time sign-in link, then show the "check your email" step.
 *
 * The address is validated before any request. The confirmation never says whether an account
 * or invite exists (the API answers the same either way; only the email differs). "I've opened the link" re-reads the session, so a
 * link opened in another tab signs this one in too: whatever renders the form reacts to `useMe`.
 */
export function MagicLinkForm({ title, description, headingLevel = "h1" }: MagicLinkFormProps) {
  const Heading = headingLevel;
  const me = useMe();
  const { inviteOnly } = useAuthConfig();
  const request = useRequestLink();
  const [email, setEmail] = useState("");
  const [touched, setTouched] = useState(false);
  const [sentTo, setSentTo] = useState<string | null>(null);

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
      <div>
        <Heading className="text-xl font-bold">Check your email</Heading>
        <p className="mt-2 text-sm text-muted">
          We sent an email to <span className="font-semibold text-ink">{sentTo}</span>.{" "}
          {sentDescription(inviteOnly)}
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
      </div>
    );
  }

  return (
    <div>
      <Heading className="text-xl font-bold">{title}</Heading>
      <p className="mt-1 text-sm text-muted">{description}</p>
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
    </div>
  );
}

import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";

import { ApiError } from "@/api/errors";
import { useVerify } from "@/api/hooks";
import { AuthLayout } from "@/components/AuthLayout";
import { ErrorAlert } from "@/components/ui/Alert";
import { Spinner } from "@/components/ui/Spinner";

const TOKEN = /^[A-Za-z0-9_-]{43}$/;

/** Read `#token=…` once, wipe it from the address bar, and trade it for a session cookie. */
export function readToken(hash: string): string | null {
  const token = new URLSearchParams(hash.replace(/^#/, "")).get("token");
  return token && TOKEN.test(token) ? token : null;
}

export function Verify() {
  const navigate = useNavigate();
  const verify = useVerify();
  const started = useRef(false);
  const [token] = useState(() => readToken(globalThis.location.hash));

  useEffect(() => {
    // The fragment never reaches a server; also keep it out of history and screenshots.
    globalThis.history.replaceState(null, "", globalThis.location.pathname);
    if (!token || started.current) return; // React may run effects twice in development
    started.current = true;
    verify.mutate(token, { onSuccess: () => void navigate("/", { replace: true }) });
  }, [token, verify, navigate]);

  if (!token || verify.isError) {
    return (
      <AuthLayout>
        <h1 className="text-xl font-bold">This link doesn't work</h1>
        <div className="mt-4">
          {verify.error instanceof ApiError && verify.error.status === 401 ? (
            <p className="text-sm text-muted">It has already been used, or it has expired.</p>
          ) : verify.isError ? (
            <ErrorAlert error={verify.error} />
          ) : (
            <p className="text-sm text-muted">The sign-in link is incomplete or malformed.</p>
          )}
        </div>
        <p className="mt-6 text-sm">
          Links work once and expire after 15 minutes.{" "}
          <Link to="/sign-in" className="font-semibold text-accent hover:underline">
            Get a new link
          </Link>
        </p>
      </AuthLayout>
    );
  }
  return (
    <AuthLayout>
      <div className="flex justify-center py-6">
        <Spinner label="Signing you in…" />
      </div>
    </AuthLayout>
  );
}

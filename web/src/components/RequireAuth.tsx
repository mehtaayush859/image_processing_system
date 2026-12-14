import type { ReactNode } from "react";
import { Navigate, Outlet, useLocation } from "react-router";

import { useMe } from "@/api/hooks";

import { ErrorAlert } from "./ui/Alert";
import { Spinner } from "./ui/Spinner";

/**
 * Renders its routes only when signed in.
 *
 * Signed-out visitors are sent to sign in (and back afterwards), unless `signedOut` is given: then
 * that public page is shown in place. A failed account check is an error, never "signed out", so a
 * signed-in user is not shown a signed-out page during an outage.
 */
export function RequireAuth({ signedOut }: { signedOut?: ReactNode }) {
  const { data: me, isPending, error } = useMe();
  const location = useLocation();
  if (isPending) {
    return (
      <div className="grid min-h-dvh place-items-center">
        <Spinner label="Loading…" />
      </div>
    );
  }
  if (error) {
    return (
      <div className="mx-auto max-w-md p-8">
        <ErrorAlert error={error} title="Can't load your account" />
      </div>
    );
  }
  if (!me) {
    if (signedOut !== undefined) return signedOut;
    const next = encodeURIComponent(location.pathname + location.search);
    return <Navigate to={`/sign-in?next=${next}`} replace />;
  }
  return <Outlet />;
}

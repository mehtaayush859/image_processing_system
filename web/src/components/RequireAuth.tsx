import { Navigate, Outlet, useLocation } from "react-router";

import { useMe } from "@/api/hooks";

import { ErrorAlert } from "./ui/Alert";
import { Spinner } from "./ui/Spinner";

/** Renders its routes only when signed in; otherwise sends the user to sign in (and back). */
export function RequireAuth() {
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
    const next = encodeURIComponent(location.pathname + location.search);
    return <Navigate to={`/sign-in?next=${next}`} replace />;
  }
  return <Outlet />;
}

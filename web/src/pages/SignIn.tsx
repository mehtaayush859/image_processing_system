import { Navigate, useSearchParams } from "react-router";

import { useMe } from "@/api/hooks";
import { AuthLayout } from "@/components/AuthLayout";
import { MagicLinkForm } from "@/components/MagicLinkForm";
import { safeNext } from "@/lib/format";

/** The stand-alone sign-in page; signed-in visitors go straight on to a safe `next`. */
export function SignIn() {
  const [params] = useSearchParams();
  const me = useMe();

  if (me.data) return <Navigate to={safeNext(params.get("next"))} replace />;

  return (
    <AuthLayout>
      <MagicLinkForm
        title="Sign in"
        description="We'll email you a sign-in link. No password needed; new here? The link creates your account."
      />
    </AuthLayout>
  );
}

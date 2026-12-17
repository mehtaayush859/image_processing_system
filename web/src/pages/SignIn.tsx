import { Navigate, useSearchParams } from "react-router";

import { useAuthConfig, useMe } from "@/api/hooks";
import { AuthLayout } from "@/components/AuthLayout";
import { MagicLinkForm } from "@/components/MagicLinkForm";
import { safeNext } from "@/lib/format";
import { signInDescription } from "@/lib/signup";

/** The stand-alone sign-in page; signed-in visitors go straight on to a safe `next`. */
export function SignIn() {
  const [params] = useSearchParams();
  const me = useMe();
  const { inviteOnly } = useAuthConfig();

  if (me.data) return <Navigate to={safeNext(params.get("next"))} replace />;

  return (
    <AuthLayout>
      <MagicLinkForm
        title={inviteOnly ? "Sign in or request access" : "Sign in"}
        description={signInDescription(inviteOnly)}
      />
    </AuthLayout>
  );
}

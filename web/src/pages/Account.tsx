import { useNavigate } from "react-router";

import { useMe, useSignOut } from "@/api/hooks";
import { PageHeader } from "@/components/AppShell";
import { ErrorAlert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { formatDate } from "@/lib/format";

export function Account() {
  const { data: me } = useMe();
  const navigate = useNavigate();
  const signOut = useSignOut();
  const signOutAll = useSignOut(true);
  const leave = () => void navigate("/sign-in", { replace: true });

  if (!me) return null; // RequireAuth renders this page only when signed in
  return (
    <>
      <PageHeader title="Account" />
      <div className="grid max-w-2xl gap-4">
        <Card className="p-5">
          <dl className="grid grid-cols-[10rem_1fr] gap-y-3 text-sm">
            <dt className="text-subtle">Email</dt>
            <dd className="break-all font-medium">{me.email}</dd>
            <dt className="text-subtle">Member since</dt>
            <dd>{formatDate(me.created_at)}</dd>
            <dt className="text-subtle">This session ends</dt>
            <dd>{formatDate(me.session_expires_at, true)}</dd>
          </dl>
        </Card>
        <Card className="flex flex-col gap-4 p-5">
          <div>
            <h2 className="font-semibold">Sign out</h2>
            <p className="mt-1 text-sm text-muted">
              "Everywhere" ends every session on every device. API keys keep working; revoke them on
              the API keys page.
            </p>
          </div>
          {(signOut.isError || signOutAll.isError) && (
            <ErrorAlert error={signOut.error ?? signOutAll.error} />
          )}
          <div className="flex flex-wrap gap-2">
            <Button
              variant="secondary"
              busy={signOut.isPending}
              onClick={() => {
                signOut.mutate(undefined, { onSettled: leave });
              }}
            >
              Sign out
            </Button>
            <Button
              variant="danger"
              busy={signOutAll.isPending}
              onClick={() => {
                signOutAll.mutate(undefined, { onSettled: leave });
              }}
            >
              Sign out everywhere
            </Button>
          </div>
        </Card>
      </div>
    </>
  );
}

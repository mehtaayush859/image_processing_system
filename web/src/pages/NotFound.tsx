import { Link, isRouteErrorResponse, useRouteError } from "react-router";

import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";

export function NotFound() {
  return (
    <Card>
      <EmptyState
        title="Page not found"
        action={
          <Link to="/" className="text-sm font-semibold text-accent hover:underline">
            Go to your images
          </Link>
        }
      >
        The address may be mistyped, or the page has moved.
      </EmptyState>
    </Card>
  );
}

/** Last-resort boundary: a render bug shows this, not a blank page (details stay in the console). */
export function RouteError() {
  const error = useRouteError();
  const missing = isRouteErrorResponse(error) && error.status === 404;
  return (
    <div className="mx-auto max-w-lg p-8">
      {missing ? (
        <NotFound />
      ) : (
        <Card>
          <EmptyState
            title="Something went wrong"
            action={
              <a href="/" className="text-sm font-semibold text-accent hover:underline">
                Reload SightGuard
              </a>
            }
          >
            An unexpected error stopped this page. Reloading usually fixes it.
          </EmptyState>
        </Card>
      )}
    </div>
  );
}

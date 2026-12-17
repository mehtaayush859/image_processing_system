import type { ReactNode } from "react";
import { Link } from "react-router";

import { Logo } from "./Logo";
import { Card } from "./ui/Card";

/** The centred card used by sign-in and link verification. */
export function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <main className="grid min-h-dvh place-items-center px-4 py-10">
      <div className="w-full max-w-sm">
        <Link to="/" className="mb-6 flex justify-center text-lg">
          <Logo size="lg" />
        </Link>
        <Card className="p-6 sm:p-8">{children}</Card>
        <nav aria-label="Policies" className="mt-6 flex justify-center gap-4 text-xs text-subtle">
          <Link to="/privacy" className="hover:text-ink">
            Privacy
          </Link>
          <Link to="/terms" className="hover:text-ink">
            Terms
          </Link>
        </nav>
      </div>
    </main>
  );
}

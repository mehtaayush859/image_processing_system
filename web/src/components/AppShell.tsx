import { clsx } from "clsx";
import { NavLink, Outlet } from "react-router";

import { useMe } from "@/api/hooks";

const NAV = [
  { to: "/", label: "Library", end: true },
  { to: "/search", label: "Search", end: false },
  { to: "/ask", label: "Ask", end: false },
  { to: "/agent", label: "Agent", end: false },
  { to: "/tools", label: "Tools", end: false },
  { to: "/keys", label: "API keys", end: false },
] as const;

function pill({ isActive }: { isActive: boolean }) {
  return clsx(
    "rounded-full px-3.5 py-1.5 text-sm font-medium transition-colors",
    isActive ? "bg-ink text-white" : "text-muted hover:bg-line/60 hover:text-ink",
  );
}

export function AppShell() {
  const { data: me } = useMe();
  const initial = me?.email.charAt(0).toUpperCase() ?? "?";
  return (
    <div className="min-h-dvh">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-10 focus:rounded-full focus:bg-surface focus:px-4 focus:py-2"
      >
        Skip to content
      </a>
      <header className="sticky top-0 z-10 border-b border-line bg-canvas/90 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-6xl items-center gap-6 px-4 sm:px-6">
          <NavLink to="/" className="flex items-center gap-2 text-base font-bold tracking-tight">
            <span
              aria-hidden="true"
              className="grid size-7 place-items-center rounded-lg bg-accent text-xs text-white"
            >
              SG
            </span>
            SightGuard
          </NavLink>
          <nav aria-label="Main" className="flex flex-1 gap-1 overflow-x-auto">
            {NAV.map((item) => (
              <NavLink key={item.to} to={item.to} end={item.end} className={pill}>
                {item.label}
              </NavLink>
            ))}
          </nav>
          <NavLink
            to="/account"
            aria-label="Account"
            title={me?.email}
            className={({ isActive }) =>
              clsx(
                "grid size-9 shrink-0 place-items-center rounded-full border text-sm font-semibold",
                isActive ? "border-accent bg-accent-soft text-accent" : "border-line bg-surface",
              )
            }
          >
            {initial}
          </NavLink>
        </div>
      </header>
      <main id="main" className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
        <Outlet />
      </main>
    </div>
  );
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: string;
  actions?: React.ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">{title}</h1>
        {description && <p className="mt-1 text-sm text-muted">{description}</p>}
      </div>
      {actions}
    </div>
  );
}

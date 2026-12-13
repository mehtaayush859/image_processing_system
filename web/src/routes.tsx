import type { RouteObject } from "react-router";

import { AppShell } from "./components/AppShell";
import { RequireAuth } from "./components/RequireAuth";
import { Account } from "./pages/Account";
import { Agent } from "./pages/Agent";
import { Ask } from "./pages/Ask";
import { AssetDetail } from "./pages/AssetDetail";
import { Keys } from "./pages/Keys";
import { Library } from "./pages/Library";
import { NotFound, RouteError } from "./pages/NotFound";
import { Search } from "./pages/Search";
import { SignIn } from "./pages/SignIn";
import { Tools } from "./pages/Tools";
import { Verify } from "./pages/Verify";

export const routes: RouteObject[] = [
  {
    errorElement: <RouteError />,
    children: [
      { path: "/sign-in", element: <SignIn /> },
      { path: "/auth/verify", element: <Verify /> },
      {
        element: <RequireAuth />,
        children: [
          {
            element: <AppShell />,
            children: [
              { index: true, element: <Library /> },
              { path: "/assets/:id", element: <AssetDetail /> },
              { path: "/search", element: <Search /> },
              { path: "/ask", element: <Ask /> },
              { path: "/agent", element: <Agent /> },
              { path: "/tools", element: <Tools /> },
              { path: "/keys", element: <Keys /> },
              { path: "/account", element: <Account /> },
              { path: "*", element: <NotFound /> },
            ],
          },
        ],
      },
    ],
  },
];

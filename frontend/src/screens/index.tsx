import { lazy, Suspense } from "react";
import type { RouteObject } from "react-router";

/** Screens load on first visit, so three.js, xyflow and the rest stay out of the first bundle. */
const Blueprints = lazy(() =>
  import("./Blueprints").then((x) => ({ default: x.BlueprintsScreen })),
);
const Console = lazy(() =>
  import("./Console").then((x) => ({ default: x.ConsoleScreen })),
);
const Fleet = lazy(() =>
  import("./Fleet").then((x) => ({ default: x.FleetScreen })),
);
const Items = lazy(() =>
  import("./Items").then((x) => ({ default: x.ItemsScreen })),
);
const Machines = lazy(() =>
  import("./Machines").then((x) => ({ default: x.MachinesScreen })),
);
const Progression = lazy(() =>
  import("./Progression").then((x) => ({ default: x.ProgressionScreen })),
);
const Registry = lazy(() =>
  import("./Registry").then((x) => ({ default: x.RegistryScreen })),
);
const Settings = lazy(() =>
  import("./Settings").then((x) => ({ default: x.SettingsScreen })),
);
const Staging = lazy(() =>
  import("./Staging").then((x) => ({ default: x.StagingScreen })),
);
const World = lazy(() =>
  import("./World").then((x) => ({ default: x.WorldScreen })),
);

const loading = (
  <div className="p-6 text-sm text-muted-foreground">Loading…</div>
);

/** One route per screen in `SCREENS` (IMPLEMENTATION_PLAN 7.2). */
export const screenRoutes: RouteObject[] = [
  {
    path: "fleet",
    element: (
      <Suspense fallback={loading}>
        <Fleet />
      </Suspense>
    ),
  },
  {
    path: "staging",
    element: (
      <Suspense fallback={loading}>
        <Staging />
      </Suspense>
    ),
  },
  {
    path: "world",
    element: (
      <Suspense fallback={loading}>
        <World />
      </Suspense>
    ),
  },
  {
    path: "items",
    element: (
      <Suspense fallback={loading}>
        <Items />
      </Suspense>
    ),
  },
  {
    path: "progression",
    element: (
      <Suspense fallback={loading}>
        <Progression />
      </Suspense>
    ),
  },
  {
    path: "blueprints",
    element: (
      <Suspense fallback={loading}>
        <Blueprints />
      </Suspense>
    ),
  },
  {
    path: "machines",
    element: (
      <Suspense fallback={loading}>
        <Machines />
      </Suspense>
    ),
  },
  {
    path: "registry",
    element: (
      <Suspense fallback={loading}>
        <Registry />
      </Suspense>
    ),
  },
  {
    path: "console",
    element: (
      <Suspense fallback={loading}>
        <Console />
      </Suspense>
    ),
  },
  {
    path: "settings",
    element: (
      <Suspense fallback={loading}>
        <Settings />
      </Suspense>
    ),
  },
];

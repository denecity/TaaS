import type { RouteObject } from "react-router";
import { SCREENS } from "@/App";

function EmptyScreen({ title }: { title: string }) {
  return (
    <div className="flex h-full items-center justify-center text-muted-foreground">
      <div className="text-center">
        <h1 className="text-lg font-semibold text-foreground">{title}</h1>
        <p className="text-sm">Arrives with the frontend phase (P12).</p>
      </div>
    </div>
  );
}

export const screenRoutes: RouteObject[] = SCREENS.map((s) => ({
  path: s.path,
  element: <EmptyScreen title={s.title} />,
}));

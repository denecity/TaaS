import {
  BlocksIcon,
  BoxIcon,
  CogIcon,
  FactoryIcon,
  GlobeIcon,
  type LucideIcon,
  NetworkIcon,
  PackageIcon,
  ScrollTextIcon,
  SettingsIcon,
  TrophyIcon,
} from "lucide-react";
import { NavLink, Outlet } from "react-router";
import { useLive } from "@/api/live";
import { cn } from "@/lib/utils";
import { useContent } from "@/stores/contentStore";
import { useFleet } from "@/stores/fleetStore";

export interface ScreenDef {
  path: string;
  title: string;
  icon: LucideIcon;
}

export const SCREENS: ScreenDef[] = [
  { path: "fleet", title: "Fleet", icon: BoxIcon },
  { path: "staging", title: "Staging", icon: NetworkIcon },
  { path: "world", title: "World", icon: GlobeIcon },
  { path: "items", title: "Items", icon: PackageIcon },
  { path: "progression", title: "Progression", icon: TrophyIcon },
  { path: "blueprints", title: "Blueprints", icon: BlocksIcon },
  { path: "machines", title: "Machines", icon: FactoryIcon },
  { path: "registry", title: "Registry", icon: CogIcon },
  { path: "console", title: "Console", icon: ScrollTextIcon },
  { path: "settings", title: "Settings", icon: SettingsIcon },
];

function StatusLine() {
  const ws = useLive();
  const online = useFleet((s) => Object.values(s.turtles).filter((t) => t.online).length);
  const total = useFleet((s) => Object.keys(s.turtles).length);
  const snapshot = useContent((s) => s.status?.active?.pack_name ?? s.status?.active?.id);
  const importing = useContent((s) => s.status?.importing);
  return (
    <div className="space-y-0.5" data-ws={ws}>
      <div className="flex items-center gap-1.5">
        <span className={cn("size-2 rounded-full", ws === "open" ? "bg-success" : ws === "connecting" ? "bg-warning" : "bg-destructive")} />
        {ws === "open" ? "live" : ws === "connecting" ? "connecting" : "offline, retrying"}
      </div>
      <div>
        {online}/{total} turtles online
      </div>
      <div className="truncate">{importing ? "importing content…" : (snapshot ?? "no content")}</div>
    </div>
  );
}

export function Shell() {
  return (
    <div className="flex h-full">
      <nav className="flex w-44 shrink-0 flex-col gap-0.5 border-r bg-card/40 p-2">
        <div className="mb-3 flex items-center gap-2 px-2 pt-1">
          <img src="/favicon.svg" alt="" className="size-6" />
          <span className="font-semibold tracking-tight">TaaS</span>
        </div>
        {SCREENS.map((s) => (
          <NavLink
            key={s.path}
            to={`/${s.path}`}
            className={({ isActive }) =>
              cn(
                "flex items-center gap-2 rounded-md px-2 py-1.5 text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground",
                isActive && "bg-accent text-foreground",
              )
            }
          >
            <s.icon className="size-4" />
            {s.title}
          </NavLink>
        ))}
        <div className="mt-auto px-2 pb-1 text-xs text-muted-foreground">
          <StatusLine />
        </div>
      </nav>
      <main className="min-w-0 flex-1 overflow-hidden">
        <Outlet />
      </main>
    </div>
  );
}

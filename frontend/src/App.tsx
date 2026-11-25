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
import { cn } from "@/lib/utils";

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

export function Shell({ status }: { status?: React.ReactNode }) {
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
        <div className="mt-auto px-2 pb-1 text-xs text-muted-foreground">{status}</div>
      </nav>
      <main className="min-w-0 flex-1 overflow-hidden">
        <Outlet />
      </main>
    </div>
  );
}

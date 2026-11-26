import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { enc } from "@/api/client";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/primitives";
import { useItemInfo } from "@/hooks/queries";
import { hashColor } from "@/lib/looks";
import { renderItemIcon } from "@/lib/iconRender";
import { cn } from "@/lib/utils";

function ItemTooltip({ item }: { item: string }) {
  const info = useItemInfo(item);
  const d = info.data;
  return (
    <div className="max-w-64 space-y-0.5">
      <div className="font-medium">{d?.name ?? item}</div>
      <div className="font-mono text-muted-foreground">{item}</div>
      {d?.mod ? <div className="text-muted-foreground">from {d.mod}</div> : null}
      {d?.tags?.length ? <div className="text-muted-foreground">{d.tags.slice(0, 6).map((t) => `#${t}`).join(" ")}</div> : null}
    </div>
  );
}

function Initials({ item, size }: { item: string; size: number }) {
  const [r, g, b] = hashColor(item);
  const name = item.split(":").pop() ?? item;
  const letters = name
    .split("_")
    .map((w) => w[0] ?? "")
    .join("")
    .slice(0, 2)
    .toUpperCase();
  return (
    <span
      className="inline-flex items-center justify-center rounded-sm font-mono font-semibold text-white"
      style={{ width: size, height: size, fontSize: size * 0.38, background: `rgb(${r * 255},${g * 255},${b * 255})` }}
    >
      {letters}
    </span>
  );
}

/**
 * An item icon: the server's pre-rendered icon, else a 3D render from the atlas in the browser, else initials.
 * Hovering shows name, mod and tags.
 */
export function ItemIcon({
  item,
  size = 32,
  count,
  className,
  tooltip = true,
  onClick,
}: {
  item: string;
  size?: number;
  count?: number;
  className?: string;
  tooltip?: boolean;
  onClick?: () => void;
}) {
  const [failed, setFailed] = useState(false);
  const fallback = useQuery({
    queryKey: ["items", "render", item],
    queryFn: () => renderItemIcon(item),
    enabled: failed,
    staleTime: Infinity,
  });
  let img: React.ReactNode;
  if (!failed) {
    img = (
      <img
        src={`/api/content/items/${enc(item)}/icon`}
        alt={item}
        width={size}
        height={size}
        style={{ imageRendering: "pixelated" }}
        onError={() => setFailed(true)}
      />
    );
  } else if (fallback.data) {
    img = <img src={fallback.data} alt={item} width={size} height={size} style={{ imageRendering: "pixelated" }} />;
  } else {
    img = <Initials item={item} size={size} />;
  }
  const body = (
    <span
      className={cn("relative inline-flex shrink-0", onClick && "cursor-pointer", className)}
      style={{ width: size, height: size }}
      onClick={onClick}
      data-item={item}
    >
      {img}
      {count !== undefined && count !== 1 ? (
        <span className="absolute -right-0.5 -bottom-0.5 rounded bg-background/80 px-0.5 font-mono text-[10px] leading-tight">{count}</span>
      ) : null}
    </span>
  );
  if (!tooltip) return body;
  return (
    <Tooltip>
      <TooltipTrigger asChild>{body}</TooltipTrigger>
      <TooltipContent>
        <ItemTooltip item={item} />
      </TooltipContent>
    </Tooltip>
  );
}

import { useQuery } from "@tanstack/react-query";
import { ArrowRightIcon, FlameIcon } from "lucide-react";
import { api, enc } from "@/api/client";
import type { Ingredient, Recipe } from "@/api/types";
import { ItemIcon } from "@/components/ItemIcon";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

const SMELTING = /smelting|blasting|smoking|campfire/;

function Slot({ children, className }: { children?: React.ReactNode; className?: string }) {
  return <div className={cn("flex size-10 items-center justify-center rounded border bg-muted/40", className)}>{children}</div>;
}

function TagIcon({ tag, count, onItem }: { tag: string; count?: number; onItem?: (id: string) => void }) {
  const members = useQuery({
    queryKey: ["items", "tag", tag],
    queryFn: () => api.get<string[]>(`content/tags/${enc(tag)}`),
    staleTime: Infinity,
    retry: false,
  });
  const first = members.data?.[0];
  return (
    <span className="relative" title={`#${tag}${members.data ? ` (${members.data.length} items)` : ""}`}>
      {first ? (
        <ItemIcon item={first} count={count} onClick={onItem ? () => onItem(first) : undefined} />
      ) : (
        <span className="font-mono text-[9px]">#{tag.split(":").pop()}</span>
      )}
      <span className="absolute -top-1 -left-1 rounded bg-info px-0.5 text-[8px] leading-tight text-white">#</span>
    </span>
  );
}

export function IngredientIcon({ ing, onItem }: { ing: Ingredient | undefined; onItem?: (id: string) => void }) {
  const opt = ing?.options?.[0];
  if (!opt) return null;
  const count = ing?.count && ing.count > 1 ? ing.count : undefined;
  if ("item" in opt) return <ItemIcon item={opt.item} count={count} onClick={onItem ? () => onItem(opt.item) : undefined} />;
  return <TagIcon tag={opt.tag} count={count} onItem={onItem} />;
}

function Outputs({ recipe, onItem }: { recipe: Recipe; onItem?: (id: string) => void }) {
  return (
    <div className="flex flex-wrap gap-1">
      {(recipe.outputs ?? []).map((o, i) => (
        <Slot key={i} className="size-12 bg-muted">
          <span title={o.chance != null && o.chance < 1 ? `${Math.round(o.chance * 100)} %` : undefined}>
            <ItemIcon item={o.item} count={o.count} onClick={onItem ? () => onItem(o.item) : undefined} />
          </span>
        </Slot>
      ))}
      {(recipe.fluid_outputs ?? []).map((f, i) => (
        <Badge key={`f${i}`} variant="info">
          {f.amount_mb} mB {f.fluid}
        </Badge>
      ))}
    </div>
  );
}

/** One recipe: crafting grid, furnace, or generic inputs → machine → outputs. */
export function RecipeView({ recipe, onItem }: { recipe: Recipe; onItem?: (id: string) => void }) {
  const inputs = recipe.inputs ?? [];
  let left: React.ReactNode;
  if (recipe.type.includes("crafting") && recipe.shape) {
    const rows = recipe.shape;
    const w = Math.max(...rows.map((r) => r.length), 1);
    left = (
      <div className="grid gap-0.5" style={{ gridTemplateColumns: `repeat(${Math.max(w, 3)}, 2.5rem)` }}>
        {Array.from({ length: 3 }).flatMap((_, y) =>
          Array.from({ length: Math.max(w, 3) }).map((__, x) => {
            const idx = rows[y]?.[x];
            return <Slot key={`${x},${y}`}>{idx != null ? <IngredientIcon ing={inputs[idx]} onItem={onItem} /> : null}</Slot>;
          }),
        )}
      </div>
    );
  } else if (recipe.type.includes("crafting")) {
    left = (
      <div className="grid grid-cols-3 gap-0.5">
        {Array.from({ length: Math.max(9, inputs.length) }).map((_, i) => (
          <Slot key={i}>{inputs[i] ? <IngredientIcon ing={inputs[i]} onItem={onItem} /> : null}</Slot>
        ))}
      </div>
    );
  } else if (SMELTING.test(recipe.type)) {
    left = (
      <div className="flex flex-col items-center gap-0.5">
        <Slot>
          <IngredientIcon ing={inputs[0]} onItem={onItem} />
        </Slot>
        <FlameIcon className="size-5 text-warning" />
      </div>
    );
  } else {
    left = (
      <div className="flex max-w-64 flex-wrap gap-0.5">
        {inputs.map((ing, i) => (
          <Slot key={i} className={ing.consumed === false ? "border-dashed" : undefined}>
            <IngredientIcon ing={ing} onItem={onItem} />
          </Slot>
        ))}
        {(recipe.fluid_inputs ?? []).map((f, i) => (
          <Badge key={`f${i}`} variant="info">
            {f.amount_mb} mB {f.fluid}
          </Badge>
        ))}
      </div>
    );
  }
  return (
    <div className="inline-flex flex-col gap-1 rounded-md border p-2" data-recipe={recipe.id}>
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <span className="font-mono">{recipe.type}</span>
        {recipe.process_type && recipe.process_type !== recipe.type ? <Badge variant="outline">{recipe.process_type}</Badge> : null}
        {recipe.duration_ticks ? <span>{(recipe.duration_ticks / 20).toFixed(1)} s</span> : null}
        {recipe.energy ? <span>{recipe.energy} FE</span> : null}
        {recipe.plannable === false ? <Badge variant="warning">not plannable</Badge> : null}
      </div>
      <div className="flex items-center gap-3">
        {left}
        <ArrowRightIcon className="size-5 text-muted-foreground" />
        <Outputs recipe={recipe} onItem={onItem} />
      </div>
    </div>
  );
}

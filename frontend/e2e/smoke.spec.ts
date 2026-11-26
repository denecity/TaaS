import { expect, test } from "@playwright/test";

/**
 * IMPLEMENTATION_PLAN P12: with a simulated swarm, open Fleet, create a `mine_region` goal from the World screen,
 * commit it in Staging and watch it finish.
 */
test("mine a box with a simulated swarm", async ({ page, request }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));

  const started = await request.post("/api/sim/live", { data: { name: "e2e", turtles: 2, world: "flat" } });
  expect(started.status()).toBe(201);
  const live = (await started.json()) as { swarm_id: string; turtle_ids: number[] };
  const turtles = (await (await request.get("/api/turtles")).json()) as { id: number; dim: string }[];
  const dim = turtles.find((t) => live.turtle_ids.includes(t.id))?.dim ?? "";
  expect(dim).toMatch(/^taas:sim_/);

  // Fleet: both turtles show up in the swarm's column.
  await page.goto("/fleet");
  await expect(page.locator("[data-turtle]")).toHaveCount(2);
  await expect(page.getByText("e2e").first()).toBeVisible();
  // The simulated swarm comes with its storage chest.
  await page.locator(`[data-swarm="${live.swarm_id}"]`).getByRole("button", { name: "swarm menu" }).click();
  await page.getByRole("menuitem", { name: "Containers" }).click();
  await expect(page.locator("[data-container]")).toHaveCount(1);
  await page.keyboard.press("Escape");

  // World: switch to the sim's dimension, draw a 2x2x2 box under the turtles and create the goal.
  await page.goto("/world");
  await page.locator('select[name="world-dim"]').selectOption(dim);
  await page.locator('[data-tool="box"]').click();
  const corners: Record<string, number> = { x1: 3, y1: 62, z1: 3, x2: 4, y2: 63, z2: 4 };
  for (const [name, v] of Object.entries(corners)) await page.locator(`input[name="${name}"]`).fill(String(v));
  await expect(page.getByText("8 blocks")).toBeVisible();
  await page.locator('select[name="box-swarm"]').selectOption(live.swarm_id);
  await page.getByRole("button", { name: "Create mine_region goal" }).click();

  // Staging: the new draft goal is open; commit it and wait for the swarm to finish.
  await expect(page).toHaveURL(/\/staging\?.*goal=/);
  await expect(page.locator('[data-goal-status="draft"]')).toBeVisible();
  await page.getByRole("button", { name: "Commit" }).click();
  await expect(page.locator("[data-goal-status]")).toHaveAttribute("data-goal-status", /planned|running|done/);
  await expect(page.locator('[data-goal-status="done"]')).toBeVisible({ timeout: 150_000 });

  // The world model saw the dig: the box is air now.
  const cell = (await (await request.get(`/api/world/block?dim=${encodeURIComponent(dim)}&x=3&y=63&z=3`)).json()) as { block: string | null };
  expect([null, "minecraft:air"]).toContain(cell.block);
  expect(errors).toEqual([]);

  await request.delete(`/api/sim/live/${live.swarm_id}`);
});

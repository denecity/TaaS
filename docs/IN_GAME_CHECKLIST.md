# In-game checklist

Things only a real Minecraft server can confirm. None of them blocks a phase. The simulator is the reference for everything else. Record the date, versions and result when a check is done.

| Id | Check | Status | Notes |
|---|---|---|---|
| F1 | Firmware v2 runs on current CC: Tweaked: connect, reconnect, chunking, abort, pose journal across a chunk unload. | open | |
| T1 | Measure tick costs per operation (move, turn, dig, place, detailed `getItemDetail`, inspect) and set the simulator defaults (`sim.tick_costs`). | open | Defaults today (`sim/turtle.py`): move 8, turn 8, dig 8, place 4, inspect 1, detail 1, other actions 1, peripheral calls 1, plus 2 per round trip (network). |
| P1 | Placement rule matrix: stairs, slabs (top and bottom), logs (all axes), directional blocks (furnace, observer, piston, hopper), torches and ladders on walls. Record what turtles actually produce. | open | The simulator assumes `sim/blocks.placed_state`: facing blocks face the turtle, stairs face the turtle's heading (bottom half), logs take the axis of the placing direction, slabs placed upwards are top slabs. |
| G1 | Geo Scanner: `cost(r)`, cooldown, result fields on the current Advanced Peripherals version. | open | The simulator assumes: free radius 8, max 16, cost `(r - 8)^2 * 0.17` (rounded up) taken from turtle fuel, 2 s cooldown, scan cube `[-r, r]^3`. |
| A1 | Names and return shapes of the Advanced Peripherals peripherals used by the typed wrappers. | open | |
| C1 | KubeJS exporter on the pack's KubeJS version: output complete, recipes match JEI/EMI for a sample of 20. | open | |
| C2 | Full import of the real `client/` folder: time, warnings, unknown recipe types, icon coverage. | open | |
| X1 | Crafty turtle crafting with shaped and shapeless recipes. Furnace port faces for drop and suck. | open | |
| M1 | Mining goal end to end on a real server: `mine_region` with 3 turtles, gravel and sand falling into dug cells, unload into a chest from each side, refuel from a fuel chest, server restart mid-task resumes from the checkpoint. | open | The simulator scenarios in `tests/scenarios/test_tasks.py` cover the same flows. |

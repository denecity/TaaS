# In-game checklist

Things only a real Minecraft server can confirm. None of them blocks a phase. The simulator is the reference for everything else. Record the date, versions and result when a check is done.

| Id | Check | Status | Notes |
|---|---|---|---|
| F1 | Firmware v2 runs on current CC: Tweaked: connect, reconnect, chunking, abort, pose journal across a chunk unload. | open | |
| T1 | Measure tick costs per operation (move, turn, dig, place, detailed `getItemDetail`, inspect) and set the simulator defaults (`sim.tick_costs`). | open | Defaults today: move 8, turn 8, dig 8, place 4, inspect 1, detail 1. |
| P1 | Placement rule matrix: stairs, slabs (top and bottom), logs (all axes), directional blocks (furnace, observer, piston, hopper), torches and ladders on walls. Record what turtles actually produce. | open | |
| G1 | Geo Scanner: `cost(r)`, cooldown, result fields on the current Advanced Peripherals version. | open | |
| A1 | Names and return shapes of the Advanced Peripherals peripherals used by the typed wrappers. | open | |
| C1 | KubeJS exporter on the pack's KubeJS version: output complete, recipes match JEI/EMI for a sample of 20. | open | |
| C2 | Full import of the real `client/` folder: time, warnings, unknown recipe types, icon coverage. | open | |
| X1 | Crafty turtle crafting with shaped and shapeless recipes. Furnace port faces for drop and suck. | open | |

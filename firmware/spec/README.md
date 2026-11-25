# Firmware spec

The text spec of the Lua environments the turtle firmware runs in. Kept here so we can check the firmware against it.

| Folder | Source | Version | License |
|---|---|---|---|
| `cc-tweaked/` | https://tweaked.cc, converted from HTML to Markdown | Site last updated 2026-11-21 (source commit `2dee09a`) | MPL-2.0, The CC: Tweaked Developers (`cc-tweaked/LICENSE`) |
| `advanced-peripherals/` | https://github.com/IntelligenceModding/Advanced-Peripherals-Documentation, branch `0.8`, copied as-is | Commit `bac4a15` (2026-10-25), Advanced Peripherals 0.8 (MC 1.21.1) | MIT, SirEndii (`advanced-peripherals/LICENSE`) |
| `API_INDEX.md` | Generated from the two folders above | Same as above | Same as above |

`API_INDEX.md` lists every documented function in one place: 551 CC:Tweaked definitions and 351 Advanced Peripherals entries (330 methods, 21 events) across peripherals, turtle upgrades, Smart Glasses modules and integrations.

## Layout
- `cc-tweaked/module/` holds the global APIs (`turtle`, `os`, `fs`, `http`, `peripheral`, `textutils`, ...).
- `cc-tweaked/peripheral/` and `cc-tweaked/generic_peripheral/` hold the built-in peripherals and the generic inventory, fluid and energy methods.
- `cc-tweaked/event/` holds every event that `os.pullEvent` can return.
- `cc-tweaked/library/` holds the `cc.*` modules loaded with `require`.
- `cc-tweaked/reference/` holds item and block detail formats, breaking changes, and feature compatibility.
- `advanced-peripherals/peripherals/` and `advanced-peripherals/turtles/` hold the Advanced Peripherals blocks and turtle upgrades.
- `advanced-peripherals/items/` and `advanced-peripherals/modules/` hold the Smart Glasses, its interface and its modules (overlay, keyboard, hotkey, ...).
- `advanced-peripherals/integrations/` holds the peripherals added for other mods (Create, Botania, Powah, AE2, ...).

## Rebuilding
1. Download the tweaked.cc pages into a folder, keeping their paths (`index.html`, `module/turtle.html`, ...).
2. Clone the Advanced Peripherals docs repo.
3. Run:
   ```
   python firmware/spec/build_spec.py <tweaked_site_dir> <ap_docs_repo_dir>
   ```

If the server runs a different Minecraft or mod version, check out the matching docs branch and rebuild.

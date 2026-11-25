# client/

TaaS reads mod-pack content from here: the mod list, display names, textures, models, block states, tags, recipes, loot tables and progression (quests, advancements).

**Nothing in this folder except this README is committed.** The files belong to Mojang and the mod authors. They are only read locally.

## What to copy in
Copy these folders from your Minecraft instance (the folder that contains `mods/`; for Prism Launcher that's `<instance>/minecraft/`, for CurseForge `<instance>/`):

| Path | Needed for |
|---|---|
| `mods/` | Everything: mod metadata, assets, data (recipes, tags, loot tables, block states) |
| `config/` | Quest books (e.g. `config/ftbquests/`) and mod settings that change recipes |
| `kubejs/` | Scripted recipe and progression changes (also where the TaaS runtime exporter writes, see below) |
| `defaultconfigs/` | Pack-wide default configs, if the pack has them |
| `resourcepacks/` | Only if the pack ships resource packs that change textures |
| `taas-export/` | Output of the TaaS runtime exporter, if you ran it (see `TaaS/docs/IMPLEMENTATION_PLAN.md`, section 5.4) |

The vanilla client jar is not needed. TaaS downloads the official jar for the right Minecraft version into its cache on first import.

## Pointing TaaS at a different folder
When TaaS runs on the same machine as your game, you can skip copying. Set `content.client_path` in `TaaS/taas.toml` to your instance folder instead, for example:

```toml
[content]
client_path = "C:/Users/<you>/AppData/Roaming/PrismLauncher/instances/<pack>/minecraft"
```

The default is this folder (`../client`, relative to `TaaS/`).

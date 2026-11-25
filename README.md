# Turtles-as-a-Service (TaaS)

Server-driven control of ComputerCraft turtle swarms: task graphs, scheduling, a shared 3D world model, a building engine, and mod-pack content import.

| Folder | What it is |
|---|---|
| [`TaaS/`](TaaS/) | **TaaS 2**, the current system (rewrite in progress). Start with [`TaaS/docs/ARCHITECTURE.md`](TaaS/docs/ARCHITECTURE.md) and [`TaaS/docs/IMPLEMENTATION_PLAN.md`](TaaS/docs/IMPLEMENTATION_PLAN.md). |
| [`TaaS_Legacy/`](TaaS_Legacy/) | The v1 proof of concept. Kept read-only as a reference for what worked in practice. Not maintained. |
| [`client/`](client/) | A copy of the Minecraft client files (mods, configs, scripts) that TaaS reads mod-pack content from. Its contents are not committed. See [`client/README.md`](client/README.md). |

`./taas.sh` opens the terminal menu for setup, starting, stopping, tests and content import. It also accepts subcommands, e.g. `./taas.sh start`.

## License
No license. All rights reserved. See [LICENSE.md](LICENSE.md).

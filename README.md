# Turtles-as-a-Service (TaaS)

Server-driven control of ComputerCraft turtle swarms: task graphs, scheduling, a shared 3D world model, a building engine, and mod-pack content import.

TaaS 2 is being rewritten from scratch. Start with:
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): what the system is and why
- [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md): how it is built
- [`firmware/SPEC.md`](firmware/SPEC.md): turtle firmware and wire protocol

| Folder | What it is |
|---|---|
| [`client/`](client/) | A copy of the Minecraft client files (mods, configs, scripts) that TaaS reads mod-pack content from. Its contents are not committed. See [`client/README.md`](client/README.md). |
| [`TaaS_Legacy/`](TaaS_Legacy/) | The v1 proof of concept, kept read-only as a reference until the rewrite is done, then deleted. |

`./taas.sh` opens the terminal menu for setup, starting, stopping, tests and content import. It also accepts subcommands, e.g. `./taas.sh start`.

## License
No license. All rights reserved. See [LICENSE.md](LICENSE.md).

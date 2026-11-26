# frontend/

The TaaS web UI: React 19, TypeScript (strict), Vite, Tailwind, TanStack Query, Zustand, React Flow (task graphs), react-three-fiber (world view). The server serves the built `dist/` in production; `./taas.sh dev` runs the Vite dev server on `:5173` with `/api`, `/ws` and `/mcp` proxied to the backend.

| Command | |
|---|---|
| `npm run dev` | Dev server |
| `npm run build` | Production build into `dist/` |
| `npm run typecheck` / `lint` | TypeScript and ESLint |
| `npm run test` | vitest (stores, websocket client, mesher, `ParamForm`, layout) |
| `npm run e2e` | Builds, starts a backend with a fresh data dir, and runs the Playwright smoke test in the installed Chrome |

Layout:
- `src/api/`: REST client, generated OpenAPI types (`generated.ts`, from `scripts/gen_types.py`; never edit by hand), the websocket client and the wiring of events into stores (`live.ts`)
- `src/stores/`: Zustand stores fed by websocket events (fleet, tasks, world sections, logs, content)
- `src/screens/`: one file per screen, loaded lazily
- `src/components/`: shared components (`GraphCanvas`, `VoxelScene`, `ParamForm`, `ItemIcon`, `RecipeView`, ...)
- `src/lib/` and `src/workers/`: the section mesher and elk layout, which run in web workers

Server state comes from REST once and from websocket events afterwards. There is no polling, except a 30 s safety refetch on Fleet.

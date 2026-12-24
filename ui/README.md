# ui — Vue 3 front end

Four places and the settings: Events, History (`performances` in the code), Library, Collection (four
checks: duplicates, missing files, tracks without a tag, titles to clean up) and
Settings (music services, folders, backups, general), plus one first page that
asks for the folders. Vite + Vue 3 + TypeScript (strict), Pinia stores, vue-i18n
(en/fr), no CSS framework, no web font.

How it is put together (see [the unified specification](../docs/SPEC-UNIFIED.md),
especially §§6.3 and 9):

- `src/styles/tokens.css` holds every colour, size and row height;
  `src/styles/base.css` holds the shared vocabulary (buttons, rows, lists,
  notices). A component only styles what is its own.
- Colours have one meaning each: green writes to Rekordbox, orange waits for you,
  red deletes or failed.
- One API client ([src/api/client.ts](src/api/client.ts)) — the refusals of the
  engine (423 Rekordbox open, 409 stale plan, 428 consent) are handled there.
- One SSE client for the job stream; stores decorate it.
- Nothing destructive is sent without a plan: the dialog shows what the engine
  answered to the dry run, and sends back that same plan.
- One helper mounts any screen in the tests
  ([src/\_\_tests\_\_/engine.ts](src/__tests__/engine.ts)): it plays the engine.

```sh
pnpm dev          # standalone against a running sidecar (localhost:5173)
pnpm test         # vitest
pnpm typecheck    # vue-tsc
pnpm build        # typecheck + production build (used by tauri build)
```

The sidecar it talks to uses your real data unless `SYNCBOX_DATA_DIR` names another
folder, and its first page fills in your real Rekordbox database: choose a copy. See
[CONTRIBUTING.md](../CONTRIBUTING.md#dev-loop-and-tests).

The app version is injected at build time from `package.json`
(`__APP_VERSION__`) — the single version source for the whole repo.

# AGENTS.md

Agent context for Kumiki. Read this before working in this repository.

Kumiki is a Python framework for kubed-io apps. Its libraries began as a copy of quick-mcp, and are being
rebuilt part by part, in the order that [the plan](docs/superpowers/plans/2026-12-29-kumiki.md#next)
gives. Don't start on a part unless the maintainer asks.

## The libraries

[CONTRIBUTING.md](CONTRIBUTING.md) says how to run the tests, how a library is laid out and how to add
one.

| Library | Import | Holds |
| --- | --- | --- |
| `modules/config` | `kubed.config` | the module that reads an app's settings: the command line, env vars, the config file and secrets. And the config loader, from quick-mcp |
| `modules/core` | `kubed.core` | `App`, which runs the commands of an app, the container, hooks, the modules that an app loads, workers and clients, and the interfaces of the config |
| `modules/devtools` | `kubed.devtools` | the dev tools, and the MCP server that serves [`plugin/`](plugin) |
| `modules/http` | `kubed.http` | endpoints on FastAPI, the server for them and the answers to errors; and from quick-mcp routes' records, their OpenAPI document and the probes |
| `modules/server` | `kubed.server` | the interface `Server`, and the commands that start, stop and serve one |
| `modules/store` | `kubed.store` | the store, the bus, the inbox and their Redis, from quick-mcp |
| `modules/telemetry` | `kubed.telemetry` | logging, telemetry and profiles' source links, from quick-mcp |
| `modules/mcp` | `kubed.mcp` | the rest of [quick-mcp](https://github.com/kubed-io/quick-mcp), which [the move](docs/superpowers/plans/2026-12-29-move.md) is taking apart |

## Read first

- [The specification](docs/superpowers/specs/Specification.md): the desired state as models, in SBVR,
  UML and SysML. It says which page owns each kind of fact, and the rules every page keeps.
- [The vocabulary](docs/superpowers/specs/vocabulary.md): use its words, and never "caller".
- [The plan](docs/superpowers/plans/2026-12-29-kumiki.md): why, what is open and what comes next.
- [The questions](docs/superpowers/plans/questions.md): what waits for the maintainer. Put a question there,
  not only in a chat. When one is answered, follow the steps at the top of that page.
- [What it looks like](docs/What-It-Looks-Like.md): a module and an app.

## The docs

`docs/` is the wiki, a repository of its own, as a submodule. Commit there first, on a wiki branch
named after yours, push that branch, then commit the new pointer here. Never push the wiki's `master`:
the wiki workflow publishes it after a merge to `main`. A wiki is flat: a page is served by its file
name, whatever folder it is in, so every name must be unique. Pages link each other by page name.

| Folder | Holds |
| --- | --- |
| `docs/` | the pages that people read |
| `docs/superpowers/specs/` | the specification |
| `docs/superpowers/plans/` | the living plan, the plan of each piece of work, and the questions |
| `docs/diagrams/` | the draw.io source |
| `docs/assets/` | pictures: the diagrams' exports, icons and images |

A change to the design changes the model that owns the fact first, then the drawing, then the
requirements table, then the plan's log. Then check it, with the `check.py` of the `model-docs` skill:

```sh
python3 scripts/check_docs.py <path to check.py>
```

## Diagrams

- Tool: draw.io
- MCP server: `drawio`
- Skill: `skill://ultrapowers/modeling/drawing-tools/SKILL.md`
- Ours: `docs/diagrams/kumiki.drawio`. Each cell's `spec` property names the ID it draws.
- New drawings go in: a new page of `docs/diagrams/kumiki.drawio`, named `<number> · <what it shows>`.
- After a change, export each page as PNG over its picture in `docs/assets/`: `kumiki-overview.png`,
  `kumiki-use-cases.png`, `kumiki-parts.png`, `kumiki-start.png`, `kumiki-reference.png`,
  `kumiki-life.png` and `kumiki-line.png`, in the order of the pages.

## Two things to know

- **Everything resolves just in time.** Don't add a check at start-up that loads or validates what
  nothing has asked for.
- **This repository is public.** No personal names, private hostnames or internal addresses.

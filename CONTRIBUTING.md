# Contributing

## Run the tests

You need [git][] and [uv][], which fetches a Python if you have none that fits. Clone the repository
with its wiki, install every library with its extras, and run every library's tests:

```sh
git clone --recurse-submodules --branch alpha https://github.com/kubed-io/kumiki.git
cd kumiki
uv sync --all-packages --all-extras
uv run pytest -n 4 --dist loadfile
```

One library's tests run alone:

```sh
uv run pytest modules/core
```

The order is shuffled on every run, and the seed is printed at the top: `--randomly-seed=<seed>`
repeats that order. A test that runs on [Redis][] skips that leg unless `STORE_TEST_REDIS_URL` names
a Redis it can write to.

Lint and format with [ruff][]. CI checks both:

```sh
uv run ruff check .
uv run ruff format .
```

## The examples

[`examples/`](examples) holds three hello-world apps built on kubed-mcp, for [MCP](examples/mcp),
[HTTP](examples/http) and the [command line](examples/cli). They are there to copy from, and their
tests show that the libraries still work together. None is published.

Their tests run with everything else, or alone:

```sh
uv run pytest examples
```

Each has a console script to run by hand, such as:

```sh
uv run kubed-example-cli greet --name you
```

Their READMEs show the rest.

## Where things live

| Path | Holds |
|---|---|
| [`modules/`](modules) | one folder for each library, each a [PyPI][] project with its own version |
| [`plugin/`](plugin) | the skills that [devtools](#the-plugin-and-devtools) serves |
| `docs/` | the [wiki][] as a git submodule: the guides, and the spec and plans under `superpowers/` |
| [`examples/`](examples) | the example apps |
| [`scripts/`](scripts) | what CI and contributors run |
| [`.github/`](.github) | the workflows, [Dependabot][], [zizmor][] and the review instructions |
| [`.links/`](.links) | a symlink to each library, so that an editor can follow `kubed.<library>` |

A library's folder is its package: `modules/core/container/` is imported as `kubed.core.container`.
`kubed` is a [namespace package][] that every library adds to, so no `kubed/__init__.py` exists.

A library's top level holds its readme, its `pyproject.toml`, its changelog and license,
`__init__.py` with the public names, `module.py` with the module that an app loads (`app.py` in an
app), and folders. Everything else is in a folder, one for each job. `modules/mcp` has one more kind
of file there: `queue.py`, `skills.py` and others only re-export code that moved, so that the apps'
imports still work.

This layout has two costs:

- Test files need names that are unique across libraries, so a new one has its library's name in it.
- Python isn't started from inside `modules/` or a library's folder, where `http/` or a file such as
  `mcp/queue.py` hides the standard library's.

## Add a library

1. Copy the shape of `modules/core`, and replace `core` with the library's name wherever it appears,
   in file names too. In `pyproject.toml`, write its own description, keywords, dependencies and
   `packages`.
2. Add `.links/kubed/<name>`, a symlink to `../../modules/<name>`.
3. If another library depends on it, add it to `[tool.uv.sources]` in the root `pyproject.toml` as
   `{ workspace = true }`.

When you add a folder of code to a library, list it in that library's `packages`: a folder that isn't
listed works in your clone and is missing from the wheel. No workflow changes in either case.

## The plugin and devtools

[`plugin/`](plugin) is a [Claude Code plugin][], and [`modules/devtools`](modules/devtools) is the
[MCP][] server that serves it. This is the whole server,
[`app.py`](modules/devtools/app.py):

```python
"""The Kumiki plugin over MCP: stdio by default, HTTP when configured."""

from pathlib import Path

from kubed.mcp import Cli, LoadedConfig, QuickMCP

from . import __version__

INSTRUCTIONS = """\
Guides for building on Kumiki, kubed-io's Python framework, which this project uses.

Before you write or change code that imports kubed.mcp, or say how it behaves, read
skill://kumiki/quickmcp/SKILL.md and then the reference page it names for your job.
If you can't read resources, call the read_resource tool with that address;
list_resources shows every guide here."""


def build(loaded: LoadedConfig) -> QuickMCP:
    mcp = QuickMCP(
        "kumiki", loaded=loaded, version=__version__, instructions=INSTRUCTIONS
    )
    mcp.add_plugin(Path(__file__).parent / "plugin")
    return mcp


cli = Cli("kubed-devtools", build=build)
```

`modules/devtools/plugin` is a symlink to `plugin/`, so an installed `kubed-devtools` carries the
same files.

### Add a skill

Make `plugin/skills/<name>/SKILL.md`, with that `<name>` and a `description` of at most 1,024
characters in its frontmatter. Files it links, such as `references/`, go in the same folder. No code
or packaging changes, and a command in `plugin/commands/` or an agent in `plugin/agents/` is the
same. Skills sit one level down, a skill's folder holds no symlinks, and a dot file in it stays out
of the wheel. Then check that the server serves it:

```sh
uv run pytest modules/devtools
```

### Run the server

It serves over stdio, and reads `plugin/` when it starts:

```sh
uv run kubed-devtools
```

Or over HTTP at `http://127.0.0.1:8000/mcp`:

```sh
uv run kubed-devtools --transport http
```

While that runs, this answers from another terminal:

```sh
curl http://127.0.0.1:8000/health
```

### Connect a client

[Claude Code][] reads `.mcp.json` from the root of a project. In this repository, which has
`kubed-devtools[mcp]` as a development dependency, this has it start the server over stdio. Another
project does it as [its README](modules/devtools/README.md#connect-your-agent) says:

```json
{
  "mcpServers": {
    "kumiki": {
      "command": "uv",
      "args": ["run", "kubed-devtools"]
    }
  }
}
```

For HTTP, start the server as above and use:

```json
{
  "mcpServers": {
    "kumiki": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp"
    }
  }
}
```

## The spec and the wiki

The design is [the specification][spec], under `docs/superpowers/specs/`. A change to it changes the
model that owns the fact first. The build doesn't need `docs/`, and an existing clone gets it with
`git submodule update --init`.

`docs/` is the wiki's own repository. Commit inside it on a wiki branch named after yours, push that
branch, then commit the `docs` pointer here. The [wiki workflow](.github/workflows/wiki.yml)
publishes it after the merge to `main`, so nobody pushes the wiki's `master`.

## Pull requests

Open a pull request against `alpha` until there is something to release. Every commit is signed. A
draft runs no checks.

## The changelog

A change to a library's source adds one short line under `[Unreleased]` in that library's
`CHANGELOG.md`, saying what someone who uses it can now do. If there is nothing to tell them, give
the pull request the `no changelog` label. Never edit a released section.

[Dependabot]: https://docs.github.com/en/code-security/dependabot
[Claude Code]: https://code.claude.com/docs/en/mcp
[Claude Code plugin]: https://code.claude.com/docs/en/plugins
[git]: https://git-scm.com/
[MCP]: https://modelcontextprotocol.io/
[namespace package]: https://peps.python.org/pep-0420/
[PyPI]: https://pypi.org/
[Redis]: https://redis.io/
[ruff]: https://docs.astral.sh/ruff/
[spec]: https://github.com/kubed-io/kumiki/wiki/Specification
[uv]: https://docs.astral.sh/uv/
[wiki]: https://github.com/kubed-io/kumiki/wiki
[zizmor]: https://docs.zizmor.sh/

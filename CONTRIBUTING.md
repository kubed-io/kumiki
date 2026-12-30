# Contributing

## Run the tests

You need [git][] and [uv][], which fetches a Python if you have none that fits. Clone the repository
with its wiki, install every module with its extras, and run every module's tests:

```sh
git clone --recurse-submodules --branch alpha https://github.com/kubed-io/kumiki.git
cd kumiki
uv sync --all-packages --all-extras
uv run pytest -n 4 --dist loadfile
```

One module's tests run alone:

```sh
uv run pytest modules/core
```

The order is shuffled on every run, and the seed is printed at the top: `--randomly-seed=<seed>`
repeats that order. A test that runs on [Redis][] skips that leg unless `STORE_TEST_REDIS_URL` names
a Redis it can write to. On macOS, `test_a_second_sigterm_during_a_slow_stop_kills_at_once` in
`modules/mcp` fails.

Lint and format with [ruff][]. CI checks both:

```sh
uv run ruff check .
uv run ruff format .
```

## Where things live

| Path | Holds |
|---|---|
| [`modules/`](modules) | one folder for each library, each a [PyPI][] project with its own version |
| `docs/` | the [wiki][] as a git submodule: the guides, and the spec and plans under `superpowers/` |
| [`scripts/`](scripts) | what CI and contributors run |
| [`.github/`](.github) | the workflows, [Dependabot][], [zizmor][] and the review instructions |
| [`.links/`](.links) | a symlink to each module, so that an editor can follow `kubed.<module>` |

A module's folder is its package: `modules/core/container/` is imported as `kubed.core.container`.
`kubed` is a [namespace package][] that every module adds to, so no `kubed/__init__.py` exists.

A module's top level holds its readme, its `pyproject.toml`, its changelog and license,
`__init__.py` with the public names, `plugin.py` with what it registers (`app.py` in an app), and
folders. Everything else is in a folder, one for each job. `modules/mcp` is a copy of
[quick-mcp][] and isn't sorted into folders yet.

This layout has two costs:

- Test files need names that are unique across modules, so a new one has its module's name in it.
- Python isn't started from inside a module's folder, where a file such as `mcp/queue.py` hides the
  standard library's.

## Add a module

1. Copy the shape of `modules/core`, and replace `core` with the module's name wherever it appears,
   in file names too. In `pyproject.toml`, write its own description, keywords, dependencies and
   `packages`.
2. Add `.links/kubed/<name>`, a symlink to `../../modules/<name>`.
3. If another module depends on it, add it to `[tool.uv.sources]` in the root `pyproject.toml` as
   `{ workspace = true }`.

When you add a folder of code to a module, list it in that module's `packages`: a folder that isn't
listed works in your clone and is missing from the wheel. No workflow changes in either case.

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

A change to a module's source adds one short line under `[Unreleased]` in that module's
`CHANGELOG.md`, saying what someone who uses it can now do. If there is nothing to tell them, give
the pull request the `no changelog` label. Never edit a released section.

[Dependabot]: https://docs.github.com/en/code-security/dependabot
[git]: https://git-scm.com/
[namespace package]: https://peps.python.org/pep-0420/
[PyPI]: https://pypi.org/
[quick-mcp]: https://github.com/kubed-io/quick-mcp
[Redis]: https://redis.io/
[ruff]: https://docs.astral.sh/ruff/
[spec]: https://github.com/kubed-io/kumiki/wiki/Specification
[uv]: https://docs.astral.sh/uv/
[wiki]: https://github.com/kubed-io/kumiki/wiki
[zizmor]: https://docs.zizmor.sh/

# Copilot code review

Read [AGENTS.md](../AGENTS.md) and [CONTRIBUTING.md](../CONTRIBUTING.md) first.

Flag a change that breaks one of these:

- `requires-python` is `>=3.11` in every module.
- `kubed` is a namespace that every module adds to. No folder named `kubed` has an `__init__.py`.
- No personal name, private hostname or internal address is in any file or commit message. The
  repository is public.
- No version is written in the tree. A module's version comes from its tag, `<module>/v1.2.3`.
- A one-line description is at most 100 characters.
- YAML lists line up with their key, and no `${{ }}` is used inside a `run:`.
- A released section of a changelog is never edited.

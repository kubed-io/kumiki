# Changelog

All notable changes to `kubed-server` are listed here, in the format of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

<!--
  These are the release notes: one short line per entry, saying what someone can now do.
  Only ever edit [Unreleased]. The sections below it shipped with a release and never change.
-->

## [Unreleased]

### Added

- Write a server of your own as a class with `start` and `stop`, and put it in your app with `@server`. Of several, each has a label: `@server("admin")`. One that can end by itself says so in `ended`.
- Run it with the commands `start`, `stop` and `serve`, which are there once the module is loaded: `app.run("serve")`, or `app.run("start")`, `app.run("work")`, `app.run("stop")`. They are replaced, renamed, removed and hooked as any other.
- Put lines of your own around one: need `ServerModule` and `await module.serve(server)`, or need the command, `serve: Command`, and call it with its hooks.
- Do something while a server that was told to stop still answers, with `@hook("server:draining")`.
- See in the log what an app serves, why that is stopped, and when it has. A server that nobody stopped is an error that names the line that started it, and what one dies of comes out of the run.

### Removed

- `ServerSettings`, `Stop` and `stop_hook` are with `QuickMCP`, in `kubed-mcp`. uvicorn comes with what uses it.

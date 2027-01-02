# Changelog

All notable changes to `kubed-config` are listed here, in the format of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

<!--
  These are the release notes: one short line per entry, saying what someone can now do.
  Only ever edit [Unreleased]. The sections below it shipped with a release and never change.
-->

## [Unreleased]

- Have an app of `kubed-core` read its settings by installing this. It lists the module `config`, which an app loads with the others, and with `App(autoload=False)` by `app.load("config")`, before anything asks for a setting. It brings the commands `schema` and `validate`.
- Declare typed config sections with `@config` and `Field`, and write their JSON Schema with `config_schema`.
- Read one top-level key by itself with `Key`, from its default, a `ConfigFile`, its env vars and its flags. A setting that states no name gets one from its place, such as `REDIS_URL`. `Key.parts` lists the env var, the flag, the type and the default of each part, and never the default of a secret.
- Turn a place off for one setting with `env=False`, `arg=False` or `file=False`, on a `Key` and in a `Field`. The schema leaves out what the file can't set.
- Take a word of the line in place of a flag with `arg=1`, and hand it to `Key.read` in `flags={1: "dinner"}`.
- Put what code sets over every source: `Key.set_by_code(path, value)` checks it, and `Key.read(code=...)` takes it.
- Read a text by a function of your own, in a key that is one value: `Key("names", list[str], marks=[Reader(split)])`. A `ValueError` of it is said with what sets the key, and without a secret.
- See every way to set a key that is missing.
- Write the schema of many keys with `keys_schema`, and find the names in a file that no key has with `unknown_keys`.
- Read a config file in another format than YAML: `ConfigFile(path, parse)` calls `parse` with what the file's name ends with and its text.
- Bring your own reference schemes, such as `op://`, with `Resolver`.
- Wait for what a reference stands for: `Key.merged` gives a key's `references` before any is read, and `resolved` takes what you found. `reference_of(secret)` says what a secret was given as. With `alone=True` the `schemes` that you hand it are all that there are, so `env://` and `file://` are none by themselves.
- Run beside a Kubernetes Service named `redis`: the `REDIS_PORT` that Kubernetes writes isn't taken for `redis.port`. A name that you state is always read.
- Import `kubed.config` in next to no time: pydantic is loaded once a name that needs it is used.

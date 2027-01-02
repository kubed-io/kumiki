# Changelog

All notable changes to `kubed-core` are listed here, in the format of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

<!--
  These are the release notes: one short line per entry, saying what someone can now do.
  Only ever edit [Unreleased]. The sections below it shipped with a release and never change.
-->

## [Unreleased]

### Added

- Run a command where an event loop runs already, as in a notebook, a test or another app: `await app.run_async("check")` is `app.run("check")` without a loop and signals of its own. What it starts goes on until the next one.
- Run a command by what has `@command`, and not only by its name: `app.run(hello)`, `app.run(ServerModule.start)`.
- Write a worker with `def` when what it calls isn't async. Its round runs in a thread, so a server beside it goes on answering. So does the `work` of a class that extends `Worker`.
- Hear at once that an async function can't be waited for, where you declare it: in `setting(read=...)`, in a `Parser`, in a `ConfigService` and in the `end` of a `Worker`.
- Get a setting whose secret is behind a reference with `config.get(...)`, without `await config.resolve(...)` first, when neither who answers it nor what that needs is async. `references.get_now(uri)` is the same for a URI.
- Have a hook after a command finish what it does: a first signal doesn't cut it off, and a second one ends the process.
- Take out a hook that a module brings, as anything else: `remove(Hook, "command:start:before:connect")`, or all of a command with `remove(Hook, "command:start:*")`. `container.names(Hook)` lists them. The `*` is for everything that has a label, and for `names` and `get_all` too.
- Put a hook on a command by its function's name as well: `@hook("command:open_the_doors:after")` is for `open-the-doors`.
- Ask for help with `-h` too. So no flag of your app can be that.
- Need a command by the name of a parameter: `async def on_end(stop: Command)`, in a hook, an endpoint or another command, and `await stop()` runs it with its hooks.
- Give a setting's flag a short form: `setting("file", dict, default={}, read=file, arg="-f --file")`, and then `app apply -f -`.
- Keep things of a type of your library's own, such as endpoints or tools, with `record(thing, label, function)`. They count, are replaced, removed and moved as anything else, and `container.records(Tool)` lists them, each with its label as it is now and whether it is the app's.
- Learn who asks by needing a `Principal`, in an endpoint, a tool, a command or a worker. It is the anonymous admin wherever nobody is checked. `with acting_as(Principal("oidc", "ann", roles={"editor"})):` says who it is in a test.
- Say who may ask for a function with `@requires("editor")`, `@requires(admin=True)` or `@public`, before or after `@api.get` and `@mcp.tool`, on a method or on a whole class. Whoever serves it checks that.
- Hand a function to another framework and have its needs filled: `needs = container.needs_of(fn)` says which parameters the container fills, `needs.left` which are left, and `await needs.fill()` fills them for one call. `container.in_call()` opens that, such as a request, and with `join=True` it is a part of the one that is open.
- Put `@command` or `@worker` on a method of any class that is in the container, whatever put it there: `@service`, `@provide`, `@client`, a function that gives one, or a `KubedModule` that is loaded. The class is built when the method is called. A class of the app that has such a method and is in no container is named in `--help`, when a command isn't found, and when the app serves.
- Put a plain class of your app in the container with `@service`. One is shared by all, and one that takes a flag is built for each call.
- Let a method be what your library records: `record(thing, label, method)` works for a dataclass that holds the method, and the thing is handed out with a function that needs the object. `container.needs_of` fills that like any other need, and `self` is never an argument.
- Build what you ask for, and what it needs, with `Container` (singleton, session and transient lifetimes), and load installed extensions with `Group`.
- Have several of one type, and ask for one by its label: `Annotated[Redis, Label("cache")]`. `Container.set_default` says which one the type alone means.
- Register a class or a function where it is defined, with `@provide`. Every container then builds it when it is asked for.
- Replace what a module registers with your app's own, whichever is loaded first: `Container(app="my_app")`.
- Do without what a module or the core brings, or call it something else: `remove(Redis)`, `remove(Command, "schema")`, `move(Command, "schema", "config schema")`. It holds whenever the module is loaded, and whoever asks by the old label gets the same thing. `container.remove` and `container.move` are for one app alone.
- Load modules with your app. A package lists its `KubedModule` in `modules.kubed.io`, and `App` loads all that are installed before the first command. Nothing is built for it. With `App(autoload=False)`, load one by name or by class: `app.load("broker")`, `app.load(OurModule)`. Anything can decide, by needing `Modules`. A module brings commands with `@command`, on a function or on a method of its own.
- Declare a setting of your app with `setting`, whatever its form: a line, `REGION = setting("region", default="north")`, a function that gives the default, or a class with a name, `@setting("server")`, whose fields say `port: int = setting(default=8080)`. Each is set by the config file, an env var or a flag. The class stays plain: it has its own properties, methods and constructor, and what doesn't say `setting` is none. A class without a name is for use in others.
- Ask for a setting as it suits you: `server: Server` is the object of your class, `region: REGION` the plain `str`, and `region: Setting[str]` the `Setting`, which knows its `name`, `type`, `default`, `doc`, `source` and whether it is `sensitive`. It is read and checked when it is asked for, once for as long as the app is there. `container.names(Setting)` lists them all and reads none.
- Use a `Setting` as its value: loop over it, compare it, ask whether it is true, and put it in a text. One with several parts prints as JSON, and a secret as `**********` at every level. `.value` is the real thing.
- Say how a text is read with `setting(read=split)`, by a function or a class of your own. `setting(read=file)` is for what a file holds, as JSON, YAML, TOML or text, and a dash is standard input: `app apply -f -`. Limits are `ge=`, `le=`, `max_length=`, `pattern=` and the like.
- Check several settings in the constructor of their class, where they are there already, and have other settings or anything else injected: `def __init__(self, poll: Poll)`. Raise a `ValueError`, there, in a reader or in a `@wrap`, and the error names the setting, its env var and its flag, and never has a secret in it.
- Mark any setting as a secret with `sensitive=True`, whatever its type is. Nothing prints it, no error quotes it, and the log masks it. `SecretStr` from `kubed.core` is pydantic's, and loads it only once there is one.
- Say one thing of a module's setting again and keep the rest: `setting("server.port", default=9000)` at the top of a file of yours. A class that extends another one does the same with `port = setting(default=9000)`.
- Check the whole config at once with `app validate`, or `await config.validate()` from `ConfigService`: all that is wrong comes in one error. `remove(Command, "validate")` takes it away.
- Put the flag of a setting anywhere in the line: `app --region x show` and `app show --region x`. Name the config file with `--config-file`, with `SHOP_CONFIG_FILE` for an app that is called shop, or with `CONFIG_FILE`. An error in it and a setting's `source` say which it was.
- Take away or rename a module's setting with `remove(Setting, "rabbitmq")` and `move(Setting, "rabbitmq", "broker")`. Whoever asks by its class still gets it.
- Read the config from your main function with `app.config`, as the file and the env vars have it: `app.run(app.config.entrypoint)`, `app.config.server.port`, `app.config["server.port"]` or `app.config[REGION]`. Only the setting that you ask for is read.
- Get any of the config in one place by needing `ConfigService`, and not each setting: `config.get("server.port")`, at any level. What has to be waited for, such as `op://`, is for `await config.resolve("token")`. `config.names()` lists them.
- Take a word by its position: `setting("entrypoint", default="breakfast", arg=1)`, and `app.run(app.config.entrypoint)` runs what `python main.py dinner` says. `--help` shows it. A word that `app.run(*sys.argv[1:])` has as a command can't be a setting's too, and that is an error.
- Say where a value can't come from: `setting("region", default="north", env=False, file=False)` leaves the flag, and `arg=False` takes that away too. Then code alone sets it.
- Declare a setting for one app while it runs, with `config.register(setting("region", default="north"))`. It takes a class with `@setting` too.
- Install `kubed-core` with nothing but pydantic beside it. An app that reads settings depends on `kubed-config` itself.
- Run an app without `kubed-config`: each setting has the default that the code gives it, and its log and its `--help` work. Install that, and the same settings are read from the line, env vars and the config file.
- Use a config of your own: put a class that extends `ConfigService` in the container and write its `get`. `app.config` is that one then, and it says the value of every setting that somebody needs. One that leaves `get` out gives each setting the default in the code.
- Read a text in any format with `Parsers`: `parsers.parse("toml", text)`, and `parsers.list()` says which there are. JSON, TOML and YAML are there, and YAML needs `pyyaml` installed. Bring another with `@parser("xml")` above a class that extends `Parser`, and take one out with `remove(Parser, "yaml")`.
- Write the config file in any of these formats. What its name ends with says which, and without an ending it is YAML. So it goes for a setting with `read=file`.
- Sort out the line and the config file when you want to, and as often as your app loads something: `config.parse_known()` leaves in `config.unknown` what no setting has by then, and `config.parse()` makes that an error.
- Ask a secret again when it may have changed, with `await password.resolve()` on its `Setting`. Whoever holds that has the new one, and so has whoever holds a `SecretStr`. Nothing reloads by itself. `await references.get("op://vault/item/field")`, by needing `References`, finds what is at a URI that only code knows.
- See which value of the config is wrong and where it came from, in one line that never shows a secret. One that is missing says every way to set it. It is a `SetupError`, so the app ends with 2.
- Print the JSON Schema of your whole config file with the command `schema`, for an editor to check the file by. It has every setting of the app and its modules, and nothing is read or opened for it. `remove(Command, "schema")` takes it away.
- Declare settings in a module and cost nobody anything: pydantic is loaded once a text has to be read, and an app whose settings are all at their defaults never loads it.
- Keep a secret where it belongs, and write `op://vault/item/field` in its place. A module says who answers a scheme with `@reference("op")` on a function of a URI, which can be async and need a client. The client is built when a setting with such a value is asked for, and not before. A scheme that nobody answers is an error that names the modules that aren't loaded.
- Put `@reference` on a method of a class that is in the container and on a class with `__call__` too, and give it several schemes: `@reference("op", "onepassword")`. With `each_time=True` a secret asks it whenever its value is got, and nobody has to wait for it.
- Replace, move or remove `env://` and `file://` like any other scheme: `remove(Reference, "env")`. `references.list()` says which there are.
- Start an app with flags, whatever its main function runs: `python main.py --port 9000` counts for `app.config.port` and for `app.run("serve")`. An app takes the arguments of its process when it is made, as `argparse` does, or those of `App("shop", args=[...])`. A test gives `args=[]`.
- Ask what nothing has taken so far, with `config.unknown`: at first that is all, and it is less after each setting that is read and after `config.parse_known()`. It has what is left of the line that the app was started with, and the names in the config file that no setting has. Your app says whether that is an error, a warning or nothing, and when.
- Set any of the config from code with `config.set("server.port", 9000)` or `app.config["server.port"] = 9000`, over every other place and before anybody has read it. A name that nothing declares can be set too. A reference in it is an error.
- Get the JSON Schema of the config file in code with `config.schema()`. The command `schema` is that method, so a class that extends Kumiki's can change it.
- Have many of what a module makes once: `@each(Connection)` on a function that gives settings by name. `Annotated[Connection, Label("orders")]` is then made by the module's own function when it is first asked for, and `@each(Connection, default="orders")` says which one the type alone means. `await container.all_names(Connection)` lists them.
- Say what your app needs to do its work with `@hook("health:ready")`: what it needs is filled in, and it returns, or raises what is wrong. `health:live` is for what only a restart mends, and `health:started` for what has to be true once. `Checks` asks them, beside the workers and the clients that are made: `await checks.ready()` gives each by name.
- List what your app talks to: `@client` is `@provide`, and `container.names(Client)` has it by name.
- Say how a client is started, stopped and asked whether it works: `@client(start="connect", stop="aclose", ping="ping")`, each the name of a method or a function of the client. Without that it is the method `start`, `stop` or `ping` of its class, if it has one. Nothing calls them but your own code.
- Start, stop and ask all of them with `Clients`: `await clients.start_all()`, `stop_all`, `await clients.ping_all()`, or `await clients.start("broker")`. Each starts after the clients that it was made with, and stops before them. `clients.list()` says what each is: `not made`, `made`, `started` or `stopped`.
- Get all of a type by label with `await container.get_all(Redis)`, or need them in anything that the container fills: `async def flush(redis: dict[str, Redis])`. The one without a label is under `""`, and it is empty when there is none.
- See the settings' flags under "global flags" in every `--help`, with their docs, env vars and defaults, and never the default of a secret.
- Count on a stop signal being heard: one that comes in the moment before the event loop begins to wait wakes it, and isn't left until something else does.
- Log with `logging.getLogger(__name__)` and nothing else: an app that runs writes every library's lines to standard error in one format. Set it with `LOG_LEVEL`, `LOG_LEVELS=httpx=debug,acme=warning` and `LOG_FORMAT=json`, their flags or `logging` in the config file. Change a default with `setting("logging.level", default="WARNING")`, or do without with `remove(Setting, "logging")`.
- Keep a library's flood out of the log with `quiet("httpx")`, until `LOG_LEVELS` names it, and what prints secrets with `hold("its.logger")`, whatever is set.
- Log an error with `exc_info=error`: what was foreseen is a part of the line, with its `log_fields()`, and a bug has its traceback. In JSON both are fields.
- Find no secret of the config in a line, a traceback or another handler's: each is written `***`, and so is a password in a URL.
- See in the log which workers an app runs, which of them nobody has started, why they are stopped, and when they have.
- Write a command that is there to go on: `await run.hold(listen)`, by needing `Run`, runs `listen` until the app is told to stop, and returns. `await run.finish(close())` is for what comes after: being told to stop again changes nothing, and it ends in its own time.
- Have something of your own go on after the command that started it, with `Background(work, "tunnel", name, stop="...")`, as a module can. When nobody stops it, the process ends with an error that names the line that started it, and what it dies of comes out of the run.
- Import a module's files without loading it. What they register counts once the module is loaded, and only in the app that loaded it.
- Give a module a lifecycle: `on_load()`, and methods with `@hook("command:serve:before")`. Its methods with `@provide` make things for the app that loaded it.
- Do something before or after a command, whoever wrote it: `@hook("command:serve:before")`, `@hook("command:*:after")` for every one, and `worker:poll:before` for the rounds of a worker. What is before it can change what goes in, `call.given["word"]`, and what is after it can give another result. The first error ends it, and is the one that whoever called the command catches. An app that wants phases makes them of commands: `app.run("init")`, then `app.run("start")`.
- Explain a command with `--help`, anywhere on the line: its docstring, its arguments and flags, and those that it shares with others. Short of a command it lists the next words. Nothing is run or opened for it.
- Print the version of the app alone with `--version`. It comes from `App(version=...)`, from the package's `__version__` or from its metadata.
- Mistype a command or a flag and nothing is opened: the line is checked before anything that the command needs is built.
- Keep an app in files beside its script: `python main.py` has the commands of the files in its folder too.
- Learn when work that a request left behind asks for something of that request, instead of getting one that nobody closes.
- Start a worker while what it needs is down: say `Unavailable`, and the next round tries again.
- Leave a class of your own unregistered when all it needs is typed, and the container builds it for whoever asks in its package. When it can't, the error says why.
- Ask for something that may not be there: `tracer: Tracer | None` is filled when anything fills `Tracer`, and is left when nothing does.
- Add to what someone else registers with `@wrap`: a function that takes a `Redis` and gives one is handed the original, and everyone who asks gets yours.
- Tell whoever is interested that something has happened in your app: `await hooks.run("order:placed", order)`, with `Hooks` as a need, calls each `@hook("order:placed")` one after another, and `hooks.all` calls them side by side. Each has its needs filled, and is a function, a method of a class in the container or a class with `__call__`.
- Run your app with `App("my-app")` and `app.run(*sys.argv[1:])`: the first word names the command, which it gets from the container and calls. It gives the exit code, by the names in `Exit`. A run is like a line in a shell: what a command has built or started is there for the next `app.run(...)`, the same client and the same worker, and ending it is for a command or a hook of your own.
- Tell the command that runs to stop, from any thread: need `Run`, and call `run.stop()`.
- Make a command of a function, or of a class with `__call__`, with `@command`, and of each method of a class with `@commands` on the class. Whoever gets one calls it, `await cmd()`, and doesn't know which it is.
- Give a parameter a flag, an env var or a place on the line with `Annotated[str, Field(arg="--group", env="GROUP")]`, in a command or in the constructor of a class. A class that owns a flag brings it to every command that needs the class, and to no other.
- Give a class what it also is without extending anything: `@traits(Readable)`. A trait names what it needs of its class, `of: Host[Resource]`, and has needs and flags of its own. A module can give one to somebody else's class: a trait with `@command("service logs")` is a command beside those of `service`.
- Work on everything that has a trait and know none of the classes: `await container.having(Pasta)`, or `trait_of(thing, Pasta)` for one.
- Go down word by word, as in `cloud ecs service find`: a command that needs `Arguments` takes a word, gets the command of that name and calls it. Any other command ends the line, so a mistake in it is an error.
- Get a thing by hand with `await container.get(Redis)`, or by a name that is known only then: `container.get(Command, "check")`. `container.names(Command)` lists them and builds none.
- Catch what was foreseen in your main function, and let `app.report(error)` say it and give the exit code. A bug keeps its traceback.
- Have a function called round after round with `@worker(every=30)`, or `every=` a function that reads it from your settings. A round that fails is logged, and the next one comes. A `KubedError` is one line, once until a round works again, and a bug has its traceback.
- Start and stop a worker where your app needs it, in a hook, a command or an endpoint: `Annotated[Worker, Label("poll")]` is the one that `@worker` made of `poll`, with `start`, `stop` and `running`. It goes on after the request that started it, and stopping it finishes its round. Nothing starts or stops one by itself.
- Have a worker leave its round in the middle when it is stopped, with `@worker(every=30, finish=False)`: for one that can hang, as when a device doesn't answer.
- List, start and stop all of them with `Workers`: `workers.list()`, `await workers.start("poll")`, `start_all`, `stop_all`. `await workers.run()` keeps an app up by them.
- Write a worker of another kind, such as one of a library: extend `Worker` and write `work`.
- See which worker your app forgot to stop: the process ends with an error that names the line that started it, and with exit code 1.
- Stop on SIGTERM or Ctrl+C with what was begun finished, for as long as that takes. A command that holds, by `run.hold`, returns then and its hooks after it are called, and the next `app.run(...)` of your main function runs as any other. A second signal ends the process at once, wherever it is.
- Raise errors that say what happened to whoever asked: extend `KubedError` by a kind, `Invalid`, `NotFound`, `Conflict`, `Denied`, `Unavailable` or `SetupError`. `known(error)` tells them from bugs, inside an `ExceptionGroup` too.
- See what was being built when something fails: a `KubedError` has it in `building`, and any other error in a note.

### Changed

- `Server` is in `kubed-server`, and so are the commands `start`, `stop` and `serve`. An app that has none of it loads nothing of it.
- A singleton and a session are built in a task of their own, so a loop that one starts doesn't go on as whoever asked first.
- The container makes things and ends none of them. What has to be closed is closed by your app, in a command or a hook that needs it: `async def log_out(router: Router): await router.log_out()`. So `Container.aclose` and `Stopping` are gone, the factory of something shared returns it, and one that yields is refused where it is written. What is made for one call, with `lifetime="transient"`, still opens before its `yield` and closes after it.
- Everyone who asks for something while it is being built gets that build's result or its error, and an asker that gives up doesn't end the build.
- Registering something else for what a container has built is a `RuntimeError`. It was ignored, or gave whoever asked next another one.
- What nothing provides, a loop, a label that nothing has and a module that can't be imported are `SetupError`s now. Each is still the `LookupError`, `TypeError`, `RuntimeError` or `ImportError` that it was.

### Fixed

- A command of a module's own can be moved to a name of two words.
- A hook on a command with several names, `@command("serve", "up")`, is called whichever of them it is run by. It was for the one name alone, in silence. `--help` has them in one line.
- An app that is collected while another event loop runs, as in an `async` test, leaves no warning of Python's.
- A command's input can be marked in the place of its default, `number: int = Field(arg="number")`, as with FastAPI and Typer. It was taken for code alone, and a word on the line for a mistake.
- A value that only an env var sets is no longer in the usage line of `--help`.
- A label that nothing has is an error for whoever calls a function by `needs_of`, and no longer left for the request to fill.
- An object of a pydantic model can be in the container of an app that has a decorator on a method. Whoever asked for a command or an endpoint got pydantic's error.
- A session isn't forgotten by its `ttl` while a call still uses it.
- A flag that is mistyped is named without what comes after it, which could be a secret.
- `Container.build_now` hands a factory of the core the container itself.
- Two tasks that ask for two things that need each other get the error that names the loop. They waited forever.
- Two threads that build with `build_now` at once get the same singleton, and it is built without the context of whoever asked.

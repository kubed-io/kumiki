"""``KubedConfig``: Kumiki's own ``ConfigService``, whose settings are those that
``setting`` declares."""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, NoReturn

from kubed.core.errors import Invalid, Misconfigured, SetupError, TooLate
from kubed.core.interfaces.config import ConfigService
from kubed.core.interfaces.setting import Setting
from kubed.core.registry.given import AppArguments
from kubed.core.registry.inputs import Arguments, Input, flag_of, is_flag
from kubed.core.registry.registry import provide
from kubed.core.registry.running import command
from kubed.core.run import Run
from kubed.core.serving.parsers import Parsers
from kubed.core.settings.declared import Bound, declared_of, of, symbol
from kubed.core.settings.there import get_later

from .by_code import ByCode
from .parts import Reads, reads_of
from .places import CONFIG_FILE, CONFIG_FLAG, FILE, Places
from .reading import in_a_line, read

if TYPE_CHECKING:
    from kubed.core.container import Container as THE_CONTAINER

    from .. import ConfigFile
else:
    from kubed.core.registry.registry import THE_CONTAINER


@dataclass(frozen=True, repr=False)
class Unknown:
    """What no setting has taken so far. It is false when there is nothing. As a text it
    has no value of the line, since that can be a secret."""

    args: tuple[str, ...] = ()
    """The words that the app was started with, but for those of a setting and those
    that a command was given."""
    file: tuple[str, ...] = ()
    """The names at the top of the config file that no setting of it has."""
    code: tuple[str, ...] = ()
    """Where code says something again of a setting that isn't there."""

    def __bool__(self) -> bool:
        return bool(self.args or self.file or self.code)

    def __str__(self) -> str:
        flags = dict.fromkeys(flag_of(each) for each in self.args if is_flag(each))
        said = [", ".join(flags)] if flags else []
        if self.args and not flags:
            said = [f"{len(self.args)} of the words that the app was started with"]
        if self.file:
            said.append(f"{', '.join(map(repr, self.file))} in the config file")
        return "; ".join([*said, *self.code])

    __repr__ = __str__


@provide(symbol=ConfigService)
class KubedConfig(ConfigService):
    """The config that the settings of an app and of its modules are, read from code,
    the command line, the env vars and the config file.

    Each is a ``Setting`` in the container, and is got from there. So no other is read
    for it, and it is the very thing that whoever needs that one has.
    """

    def __init__(self, container: THE_CONTAINER) -> None:
        self._container = container
        self._settings = of(container)
        self._its_places: tuple[Any, Any] = (None, None)
        self._by_code = ByCode(self._settings)
        self._given = container.values.get(AppArguments) or AppArguments()
        self._with: dict[str, Any] = {}  # the text of each flag, when it was read
        self._file: ConfigFile | None = None
        self._named = ""  # by what the file is, once it was looked for
        self._in_file: set[str] = set()  # the names in the file that are known
        self._parsed = False
        self._lock = threading.RLock()

    @property
    def _places(self) -> Places:
        if self._its_places[0] is not (now := self._settings.there()):
            self._its_places = now, Places(self._settings)
        return self._its_places[1]

    # -- the values --------------------------------------------------------------------

    def get(self, path: Any) -> Any:
        """The value at ``path``: that of a setting, or what is in it at any level, as
        ``server.port``, ``stations.north.url`` or ``steps.0.command``. A class of
        settings, or what ``setting(...)`` gave, stands for its path.

        The first one sorts out the line and the file. What has to be waited for, such
        as what is behind ``op://``, is an error until somebody has resolved it."""
        try:
            if not self._parsed:
                self.parse_known()
            return super().get(path)
        except (Invalid, Misconfigured):
            # Whoever asks how the app is started doesn't know yet what it needs.
            self._given.explain()
            raise

    async def resolve(self, path: Any) -> Any:
        """The same, and it waits for what has to be waited for. Of the line and the
        file it takes what is that setting's own, and the rest stays unknown."""
        return await get_later(self._container, path)

    def set(self, path: str, value: Any) -> None:
        """Has code say what is at ``path``, over the file, the env vars and the flags:

            config.set("server.port", 9000)
            config.set("server", {"host": "example.com", "port": 9000})
            config.set("started_by", "cron")  # which nothing declares, so code alone

        It has to come before anybody has read that setting, since whoever holds the old
        value would go on with it. It is checked now, and can't be a reference: for what
        is behind a URI that code knows there is ``References``. A mapping sets what it
        has of a class of settings. For any other setting it is the whole value.
        """
        self._by_code.set(self._container, path, value)

    def register(self, thing: Any) -> None:
        """Has one more setting for this app alone, as ``setting`` at the top of a file
        has it for all: what ``setting(...)`` gives, or a class with ``@setting``.

            config.register(setting("region", default="north"))

        It has to come before anybody has read one of that name."""
        self._by_code.register(self._container, declared_of(thing))

    @command
    def schema(self) -> dict[str, Any]:
        """Prints the JSON Schema of the config file.

        It has every setting of the app and of its modules. An editor checks the file by
        it when the file names it under $schema. No value is read for it, and nothing is
        opened.
        """
        return self._places.schema()

    @command
    async def validate(self) -> None:
        """Checks the whole config.

        Every setting is read for it, and so is standard input for one that is a dash.
        All that is wrong comes in one error. When nothing is, nothing is said.
        """
        # Once there are more settings, as after a module was loaded, it can be called
        # again: what was read stays as it is.
        self.parse_known()
        wrong = []
        for name in self.names():
            try:
                await self._container.get(Setting, name)
            except SetupError as error:
                wrong.append(str(error))
        if wrong:
            raise Misconfigured("\n  ".join(dict.fromkeys(wrong)))

    # -- what is known of what the app was given ---------------------------------------

    def parse_known(self) -> None:
        """Sorts out which setting has what of the line and of the file, for those that
        there are by now. Once a module was loaded, it can be called again.

        No value is checked, and no secret is got."""
        places = self._places
        with self._lock:
            self._the_file()
            self._given.lift(places.owned)
            for number, names in places.words.items():
                self._given.place(number, any(each.many for each in names.values()))
            closed = self._by_code.is_closed
            self._in_file.update(each for each in self.names() if not closed(each))
            self._parsed = True

    @property
    def unknown(self) -> Unknown:
        """What the app was given and no setting has taken so far: words of the line
        that it was started with, and names in the config file. At first that is all of
        it, and each ``parse_known`` and ``resolve`` leaves less. Nothing is said of it
        anywhere, so what to make of it is for the app, and when:

            config.parse_known()
            if config.unknown:
                log.warning("unknown: %s", config.unknown)
        """
        file = self._the_file()  # whose flag is known then
        args = tuple(self._given.unused())
        nobodys = tuple(self._settings.said_of_nothing())
        if file is None:
            return Unknown(args, (), nobodys)
        from .. import unknown_keys

        with in_a_line():
            return Unknown(args, unknown_keys(file, self._in_file), nobodys)

    @property
    def file(self) -> str | None:
        """What ``--config-file`` says, or ``SHOP_CONFIG_FILE`` for an app that is
        called shop, or else ``CONFIG_FILE``."""
        self._the_file()
        return None if self._file is None else self._file.path

    def _the_file(self) -> ConfigFile | None:
        """The config file, which is read once, or None. Its flag is this one's own."""
        with self._lock:
            if not self._named:
                path, self._named = self._path()
                self._with[CONFIG_FLAG] = path if self._named == CONFIG_FLAG else None
                if path:
                    from .. import ConfigFile

                    self._file = ConfigFile(path, self._parsed_by)
        if self._file is not None:
            try:
                with in_a_line():
                    self._file._data()
            except Misconfigured as error:
                raise Misconfigured(f"{error}. It is named by {self._named}") from None
        return self._file

    def _parsed_by(self, format: str, text: str) -> Any:
        from .. import ConfigError

        try:
            return self._container._now(Parsers, (), None).parse(format, text)
        except SetupError as error:  # nobody reads that format
            raise ConfigError(str(error)) from None

    def _path(self) -> tuple[str, str]:
        """Where the file is, and what says so: the flag, or the env var that has the
        app's name in it, or else the one that all apps have."""
        run = self._container.values.get(Arguments)
        for line in filter(None, (run, self._given)):
            line.lift({CONFIG_FLAG: FILE})
            if (path := line.settings.get(CONFIG_FLAG) or "").strip():
                return path, CONFIG_FLAG
        for name in self._env_vars():
            if (path := os.environ.get(name, "")).strip():
                return path, name
        return "", CONFIG_FILE

    def _env_vars(self) -> list[str]:
        """Those that can name the file, the first one first."""
        app = self._container.values.get(Run)
        return [*([f"{_as_env(app.name)}_{CONFIG_FILE}"] if app else []), CONFIG_FILE]

    def _texts(self, it: Reads) -> dict[str | int, Any]:
        """The text of each flag of ``it``, and of each word that is for it, which it
        takes: from what the command that runs was given, or else the app."""
        given, run = self._given, self._container.values.get(Arguments)
        lines = [each for each in (run, given) if each is not None]
        for line in lines:
            line.lift(self._places.owned_by(it))
        found: dict[str | int, Any] = {}
        for one in it.inputs:
            if one.arg is not None:
                texts = (e.settings[one.arg] for e in lines if one.arg in e.settings)
                found[one.arg] = next(texts, None)
            elif one.word is not None:
                many = one.kind == "repeated"
                # Which word it is can only be told without the flags of all others.
                line = given.less(self._places.owned)
                found[one.word] = line.at(one.word, many, one.path)
                given.place(one.word, many)
        return {name: text for name, text in found.items() if text is not None}

    # -- what the framework calls ------------------------------------------------------

    def read(self, setting: Bound, needs: Any) -> Any:
        """The ``Setting`` of this one, or what gives it once it is awaited."""
        it = reads_of(self._settings, setting)
        self._places.check_names(it)
        with self._lock:
            file, texts = self._the_file(), self._texts(it)
            if it.parts[0].file:
                self._in_file.add(setting.name)
        for each in filter(None, (each.arg for each in it.inputs)):
            self._with[each] = texts.get(each)
        code = self._by_code.given(setting.declared)
        return read(self._container, it, needs, texts, code, file, self._named)

    def take(self, line: Arguments) -> None:
        """Takes the flags of every setting from ``line``, wherever they stand, for who
        is to read them. Another value for one that was read already is an error."""
        settings, places = self._settings, self._places
        self._by_code.keep_secrets()  # as the log forgets them between two runs
        line.behind = self._on_the_apps_line
        if line.owned is places.owned:  # and so there are no more since the last time
            return
        line.owned = places.owned
        for flag in line.lift(places.owned):
            names = places.flags.get(flag, {})
            for each in places.owned[flag].written:
                places.one_owner(f"flag {each}", places.flags.get(each, {}))
            for name in names:
                its = symbol(name)
                if len(settings.there().settings[name]) > 1:
                    settings.meanings.of(its)  # which says whose they are
                if its in settings.meanings.built and self._differs(flag, line):
                    _was_read(f"the setting {name!r}", flag)
            if flag == CONFIG_FLAG and self._named and self._differs(flag, line):
                _was_read("the config file", flag)

    def _differs(self, flag: str, line: Arguments) -> bool:
        """A main function can give each of its commands the same line."""
        return self._with.get(flag, _NONE) != line.settings.get(flag)

    def _on_the_apps_line(self, flag: str) -> Any:
        """The text of a setting's flag that a command has too, which takes it."""
        with self._lock:
            self._given.lift({flag: self._places.owned[flag]})
        return self._given.settings.get(flag)

    def inputs(self) -> list[Input]:
        """What the settings take. Reads none of them."""
        words = self._places.words
        its = [each for n in sorted(words) for each in words[n].values()]
        flags = [each.input for each in self._places.owned.values()]
        either = " or ".join(self._env_vars())
        flags = [replace(e, env=either) if e is FILE.input else e for e in flags]
        return [*its, *flags]

    def __setattr__(self, name: str, value: Any) -> None:
        if not name.startswith("_"):
            raise AttributeError(f'set it by its path: app.config["{name}"] = ...')
        super().__setattr__(name, value)


_NONE: Any = object()


def _was_read(what: str, flag: str) -> NoReturn:
    raise TooLate(f"{what} was read before the line was, so {flag} can't set it now")


def _as_env(name: str) -> str:
    return re.sub(r"\W", "_", name).upper()

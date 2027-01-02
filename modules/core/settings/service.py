"""``KubedConfig``: Kumiki's own ``ConfigService``, whose settings are those that
``setting`` declares."""

from __future__ import annotations

import os
import re
import threading
from typing import TYPE_CHECKING, Any, NoReturn

from ..errors import Invalid, Misconfigured, SetupError, TooLate
from ..interfaces.config import ConfigService
from ..interfaces.setting import Setting
from ..registry.given import AppArguments
from ..registry.inputs import Arguments, Input
from ..registry.registry import provide
from ..registry.running import command
from ..run import Run
from .bound import in_a_line
from .by_code import ByCode
from .declared import Bound, declared_of, of, symbol
from .places import CONFIG_FILE, CONFIG_FLAG, FILE, Places
from .reading import Given, read
from .there import get_later
from .unknown import Unknown

if TYPE_CHECKING:
    from kubed.config import ConfigFile

    from ..container import Container as THE_CONTAINER
else:
    from ..registry.registry import THE_CONTAINER


@provide(symbol=ConfigService)
class KubedConfig(ConfigService):
    """The config that the settings of an app and of its modules are, read from code,
    the command line, the env vars and the config file.

    Each is a ``Setting`` in the container, and is got from there. So no other is read
    for it, and it is the very thing that whoever needs that one has.
    """

    def __init__(self, container: THE_CONTAINER) -> None:
        super().__init__(container)  # type: ignore[call-arg]
        self._container = container
        self._settings = of(container)
        self._places = Places(self._settings)
        self._by_code = ByCode(self._settings)
        self._given = container.values.get(AppArguments) or AppArguments()
        self._with: dict[str, Any] = {}  # the text of each flag, when it was read
        self._file: ConfigFile | None = None
        self._named = ""  # by what the file is, once it was looked for
        self._in_file: set[str] = set()  # the names in the file that are known
        self._parsed = False
        self._lock = threading.RLock()

    def __copy__(self) -> KubedConfig:
        """One that knows what this one does, and takes nothing away from it."""
        found = type(self).__new__(type(self))
        vars(found).update(vars(self))
        found._given, found._in_file = self._given.less({}), {*self._in_file}
        found._with = {**self._with}
        return found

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
        there = self._places.there()
        with self._lock:
            self._the_file()
            self._given.lift(there.owned)
            for number, names in there.words.items():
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
        args, file = tuple(self._given.unused()), self._the_file()
        nobodys = tuple(self._settings.said_of_nothing())
        if file is None:
            return Unknown(args, (), nobodys)
        from kubed.config import unknown_keys

        with in_a_line():
            return Unknown(args, unknown_keys(file, self._in_file), nobodys)

    @property
    def file(self) -> str | None:
        """What ``--config-file`` says, or ``SHOP_CONFIG_FILE`` for an app that is
        called shop, or else ``CONFIG_FILE``."""
        self._the_file()
        return None if self._file is None else self._file.path

    def _the_file(self) -> ConfigFile | None:
        """The config file, which is read once, or None. It is looked for without taking
        its flag, which is as unknown as before until a setting is read."""
        with self._lock:
            if not self._named:
                path, self._named = self._path()
                self._with[CONFIG_FLAG] = path if self._named == CONFIG_FLAG else None
                if path:
                    from kubed.config import ConfigFile

                    self._file = ConfigFile(path)
        if self._file is not None:
            try:
                with in_a_line():
                    self._file._data()
            except Misconfigured as error:
                raise Misconfigured(f"{error}. It is named by {self._named}") from None
        return self._file

    def _path(self) -> tuple[str, str]:
        """Where the file is, and what says so: the flag, or the env var that has the
        app's name in it, or else the one that all apps have."""
        its, run = {CONFIG_FLAG: FILE}, self._container.values.get(Arguments)
        if run is not None:
            run.lift(its)
        lines = filter(None, (run, self._given.less(its)))
        for path in (each.settings.get(CONFIG_FLAG) for each in lines):
            if path and path.strip():
                return path, CONFIG_FLAG
        app = self._container.values.get(Run)
        for name in [f"{_as_env(app.name)}_{CONFIG_FILE}"] if app else []:
            if (path := os.environ.get(name, "")).strip():
                return path, name
        path = os.environ.get(CONFIG_FILE, "")
        return path if path.strip() else "", CONFIG_FILE

    def _texts(self, it: Bound) -> dict[str | int, Any]:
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
                line = given.less(self._places.there().owned)
                found[one.word] = line.at(one.word, many, one.path)
                given.place(one.word, many)
        return {name: text for name, text in found.items() if text is not None}

    # -- what the framework calls ------------------------------------------------------

    def read(self, setting: Bound, needs: Any) -> Any:
        """The ``Setting`` of this one, or what gives it once it is awaited."""
        it = setting
        self._places.check_names(it)
        with self._lock:
            file, texts = self._the_file(), self._texts(it)
            if it.parts[0].file:
                self._in_file.add(it.name)
        for each in filter(None, (each.arg for each in it.inputs)):
            self._with[each] = texts.get(each)
        code = self._by_code.given(it.declared)
        given = Given(file, self._named, texts, code)
        return read(self._container, it, given, needs, it.declared.made)

    def take(self, line: Arguments) -> None:
        """Takes the flags of every setting from ``line``, wherever they stand, for who
        is to read them. Another value for one that was read already is an error."""
        settings, places = self._settings, self._places
        self._by_code.keep_secrets()  # as the log forgets them between two runs
        there = places.there()
        line.behind = self._on_the_apps_line
        if line.owned is there.owned:  # and so there are no more since the last time
            return
        line.owned = there.owned
        for flag in line.lift(there.owned):
            names = there.flags.get(flag, {})
            for each in there.owned[flag].written:
                places.one_owner(f"flag {each}", there.flags.get(each, {}))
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
            self._given.lift({flag: self._places.there().owned[flag]})
        return self._given.settings.get(flag)

    def inputs(self) -> list[Input]:
        """What the settings take. Reads none of them."""
        there = self._places.there()
        words = [each for n in sorted(there.words) for each in there.words[n].values()]
        return [*words, *(each.input for each in there.owned.values())]

    def __setattr__(self, name: str, value: Any) -> None:
        if not name.startswith("_"):
            raise AttributeError(f'set it by its path: app.config["{name}"] = ...')
        super().__setattr__(name, value)


_NONE: Any = object()


def _was_read(what: str, flag: str) -> NoReturn:
    raise TooLate(f"{what} was read before the line was, so {flag} can't set it now")


def _as_env(name: str) -> str:
    return re.sub(r"\W", "_", name).upper()

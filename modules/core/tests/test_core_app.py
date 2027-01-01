"""An app is made, used and closed (RULE-19, RULE-20, RULE-34, RULE-46, RULE-47)."""

from __future__ import annotations

import signal
import socket
import subprocess
import sys
import textwrap
import threading
import time

import pytest
from entrypoint_dists import dist

from kubed.core import App, KubedError
from kubed.core.registry.running import Command

pytestmark = pytest.mark.unit

HEAD = """
from __future__ import annotations
import asyncio, contextvars, signal, sys, time
from collections.abc import AsyncIterator
from kubed.core import (
    App, CommandEnded, CommandStarting, Exit, RoundEnded, RoundStarting, Server, Stopping,
    command, hook, provide, worker, KubedError,
)
SEEN = []

class Feed: ...

@provide
async def feed() -> AsyncIterator[Feed]:
    SEEN.append("open")
    yield Feed()
    SEEN.append("closed")
"""
# Answers until told to stop, and then finishes for a moment.
SERVER = """
@provide(symbol=Server)
class Mine(Server):
    def __init__(self, feed: Feed):
        self.told = asyncio.Event()
    async def serve(self):
        SEEN.append("serving")
        await self.told.wait()
        await asyncio.sleep(0.05)
        SEEN.append("drained")
    async def stop(self):
        SEEN.append("stop")
        self.told.set()
"""


@pytest.fixture
def make(written):
    """The app whose file has ``sources``, and that file."""

    def made(*sources: str, **options):
        module = written.load(
            "acme_app.main", HEAD + "\n".join(textwrap.dedent(s) for s in sources)
        )
        return App("acme-app", file="acme_app.main", **options), module

    return made


# -- making it -------------------------------------------------------------------------


def test_what_only_the_apps_file_imports_replaces_the_modules(written):
    written.write("sdk", "class Client: ...")
    head = (
        "from sdk import Client\nfrom kubed.core import KubedModule, command, provide\n"
    )
    theirs = (
        "class Plug(KubedModule): ...\n@provide\ndef client() -> Client: return 'plug'"
    )
    plug = written.load("plug", head + theirs)
    written.write("acme_app.own", head + "@provide\ndef c() -> Client: return 'app'")
    ask = "@command\ndef ask(client: Client): SEEN.append(client)\n"
    written.write("acme_app.main", f"{head}from acme_app import own\nSEEN=[]\n{ask}")
    app = App("acme-app", file="acme_app.main")
    app.load(plug.Plug)
    assert app.run("ask") == 0
    assert sys.modules["acme_app.main"].SEEN == ["app"]


def test_its_file_is_the_one_that_makes_it(written):
    module = written.load(
        "acme_app.main",
        """
        from kubed.core import App
        class Mine(App):
            def __init__(self): super().__init__("acme-app")
        def make(): return App("acme-app"), Mine()
        """,
    )
    assert [each.container.meanings.app for each in module.make()] == [
        "acme_app",
        "acme_app",
    ]


def test_a_file_that_cannot_be_imported_is_an_error():
    with pytest.raises(ModuleNotFoundError, match="acme_nowhere"):
        App("acme", file="acme_nowhere")


# -- a command -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "code", "said"),
    [
        ("pass", 0, ""),
        ("return Exit.FAILED", 1, ""),
        ("return Exit.INVALID", 2, ""),
        ("return 21", 0, "21\n"),
        ("return 'hi'", 0, "hi\n"),
        ("return {'a': 1}", 0, '{\n  "a": 1\n}\n'),
        ("return True", 0, "true\n"),
        ("raise SystemExit(4)", 4, ""),
        ("raise SystemExit", 0, ""),
    ],
)
def test_a_command_gives_an_exit_code_or_is_printed(make, capsys, body, code, said):
    app, module = make(SERVER, f"@command\ndef list_all(feed: Feed): {body}")
    assert app.run("list-all") == code
    assert capsys.readouterr().out == said
    assert module.SEEN == ["open", "closed"]  # and no server (RULE-20)


def test_leaving_with_a_text_says_it_and_fails(make, capsys):
    app, _ = make("@command('leave')\nasync def x(): sys.exit('no such thing')")
    assert app.run("leave") == 1
    assert capsys.readouterr().err == "no such thing\n"


def test_a_command_that_fails_still_closes_everything(make):
    app, module = make("@command\ndef bad(feed: Feed): raise ValueError('bad')")
    with pytest.raises(ValueError, match="bad"):
        app.run("bad")
    assert module.SEEN == ["open", "closed"]
    with pytest.raises(ValueError, match="bad"):
        app.run("bad")  # and it can be used again


def test_what_a_module_decorates_is_not_the_apps_command(written, make):
    written.load("plug", "from kubed.core import command\n@command\ndef sync(): ...")
    app, _ = make("@command\ndef check(): ...")
    with pytest.raises(
        LookupError, match=r"no command 'sync': it has schema, serve, check$"
    ):
        app.run("sync")


def test_a_modules_command_is_in_the_apps_group(written, make, tmp_path):
    written.write("plug", "def sync(): raise SystemExit(5)")
    dist(tmp_path, "plug", "commands.acme_app.kubed.io", {"sync": "plug:sync"})
    app, _ = make()
    assert app.run("sync") == 5
    with pytest.raises(LookupError, match=r"it has schema, serve, sync$"):
        app.run("other")


def test_two_commands_of_one_name_are_an_error(make):
    app, _ = make("@command('a')\ndef one(): ...\n@command('a')\ndef two(): ...")
    with pytest.raises(LookupError, match=r"Command labelled 'a' twice.*one.*two"):
        app.run("a")


def test_an_app_can_have_a_serve_of_its_own(make):
    app, module = make(SERVER, "@command\ndef serve(): SEEN.append('mine')")
    assert app.run("serve") == 0
    assert module.SEEN == ["mine"]


def test_what_the_container_does_not_fill_can_be_given(make, capsys):
    app, _ = make("@command\ndef greet(feed: Feed, name: str): return f'hi {name}'")
    assert app.run("greet", name="bob") == 0
    assert capsys.readouterr().out == "hi bob\n"


def test_a_command_is_a_thing_in_the_container(make):
    app, _ = make("""
        from typing import Annotated
        from kubed.core import Label
        from kubed.core.registry.running import Command
        @command
        def one(): return "one"
        @command
        def other(first: Annotated[Command, Label("one")]): SEEN.append(first.function())
    """)
    app.run("other")
    assert sys.modules["acme_app.main"].SEEN == ["one"]


SOURCES = {
    "good": "def go(): return 'went'",
    "bad": "def go(): ...\nraise RuntimeError('no')",
}


def test_only_the_module_that_is_asked_for_is_loaded(written, make, tmp_path):
    for name in ("good", "bad"):
        written.write(f"plug_{name}", SOURCES[name])
        dist(tmp_path, name, "commands.acme_app.kubed.io", {name: f"plug_{name}:go"})
    app, _ = make()
    assert app.container.names(Command) == ["schema", "serve", "bad", "good"]
    assert not {"plug_good", "plug_bad"} & set(sys.modules)
    assert app.run("good") == 0
    assert "plug_bad" not in sys.modules
    with pytest.raises(ImportError, match=r"'bad' \(registered by bad\) failed"):
        app.run("bad")


def test_two_modules_with_one_command_trouble_only_whoever_asks_for_it(
    written, make, tmp_path
):
    written.write("plug", "def go(): ...")
    for name, more in (("one", {"fine": "plug:go"}), ("two", {})):
        points = {"sync": "plug:go", **more}
        dist(tmp_path, name, "commands.acme_app.kubed.io", points)
    app, _ = make()
    assert app.run("fine") == 0
    with pytest.raises(LookupError, match=r"more than one module has .*: one and two"):
        app.run("sync")


async def test_get_is_by_type_and_by_name(make):
    app, module = make("@command\ndef check(): ...\n@command\ndef other(): ...")
    box = app.container
    assert (await box.get(Command, "check")).function is module.check
    assert await box.get(module.Feed) is await box.get(module.Feed)
    with pytest.raises(
        LookupError, match="the labels are 'check', 'other', 'schema', 'serve'"
    ):
        await box.get(Command, "chekc")
    with pytest.raises(LookupError, match="could be any of several"):
        await box.get(Command)
    await box.aclose()


def test_what_a_server_starts_is_not_in_the_commands_own_call(make):
    app, module = make("""
        from kubed.core import Container
        class Work: ...
        @provide(lifetime="transient")
        def work() -> Work: return Work()
        @provide(symbol=Server)
        class Mine(Server):
            def __init__(self, box: Container): self.box = box
            async def serve(self):
                async def request(): SEEN.append(await self.box.get(Work))
                await asyncio.gather(request(), request())
            async def stop(self): ...
    """)
    app.run("serve")
    one, two = module.SEEN
    assert one is not two


def test_a_command_is_told_before_and_after(make):
    app, module = make("""
        @hook(CommandStarting)
        def before(at: CommandStarting): SEEN.append(at)
        @hook(CommandEnded)
        def after(at: CommandEnded): SEEN.append(at)
        @command
        def bad(): raise ValueError
    """)
    with pytest.raises(ValueError):
        app.run("bad")
    starting, ended = module.SEEN
    assert (starting.command, ended.command) == ("bad", "bad")
    assert isinstance(ended.error, ValueError)


# -- serving ---------------------------------------------------------------------------


def test_serving_ends_in_order_when_it_is_told_to(make):
    app, module = make(
        SERVER,
        """
        @hook(Stopping)
        def release(): SEEN.append("stopping")
        @worker(every=60)
        def ends_it(app: App): app.stop()
        """,
    )
    app.run("serve")
    assert module.SEEN == [
        "open",
        "serving",
        "stopping",
        "stop",
        "drained",
        "closed",
    ]


def test_it_can_be_told_from_another_thread(make):
    app, module = make(SERVER)
    timer = threading.Timer(0.1, app.stop)
    timer.start()
    app.run("serve")
    assert module.SEEN[-1] == "closed"
    app.stop()  # with nothing running, as a main function ends with it


def test_a_server_that_ends_by_itself_ends_the_app(make):
    app, module = make("""
        @provide(symbol=Server)
        class Pipe(Server):
            async def serve(self): SEEN.append("end of input")
            async def stop(self): SEEN.append("never")
        @worker(every=60)
        def tick(): SEEN.append("tick")
        @worker
        async def waits(): await asyncio.Event().wait()
    """)
    app.run("serve")
    assert module.SEEN == ["end of input", "tick"]


def test_a_server_that_fails_is_the_error_and_the_rest_closes(make):
    app, module = make("""
        @provide(symbol=Server)
        class Broken(Server):
            def __init__(self, feed: Feed): ...
            async def serve(self): raise OSError("the port is taken")
            async def stop(self): ...
    """)
    with pytest.raises(OSError, match="taken"):
        app.run("serve")
    assert module.SEEN == ["open", "closed"]


def test_an_installed_server_is_served_and_several_need_a_name(written, make, tmp_path):
    for name in ("http", "stdio"):
        written.write(
            f"serve_{name}",
            f"""
            from kubed.core import Server
            SEEN = []
            class Mine(Server):
                async def serve(self): SEEN.append({name!r})
                async def stop(self): ...
            """,
        )
        dist(tmp_path, name, "servers.kubed.io", {name: f"serve_{name}:Mine"})
        app, _ = make()
        if name == "http":
            app.run("serve")
    with pytest.raises(
        LookupError,
        match=r"Server alone could be any of several: the labels are 'http', 'stdio'",
    ):
        app.run("serve")
    assert "serve_stdio" not in sys.modules


def test_with_nothing_to_serve_it_says_so(make):
    with pytest.raises(LookupError, match="there is nothing to serve"):
        make()[0].run("serve")


# -- workers ---------------------------------------------------------------------------


def test_a_worker_goes_round_and_a_failed_round_is_not_the_end(make, caplog):
    app, module = make("""
        class Pace: seconds = 0.01
        def pace(pace: Pace) -> float: return pace.seconds
        @hook(RoundEnded)
        def ended(at: RoundEnded): SEEN.append((at.worker, type(at.error)))
        @worker(every=pace)
        async def poll(app: App):
            if len(SEEN) == 2: app.stop()
            if len(SEEN) == 1: raise ValueError("no answer")
    """)
    app.run("serve")
    assert [
        ("poll", type(None)),
        ("poll", ValueError),
        ("poll", type(None)),
    ] == module.SEEN
    assert "a round of the worker poll failed" in caplog.text


def test_a_round_starts_on_time_however_long_the_last_one_took(make):
    app, module = make("""
        @worker(every=0.1)
        async def poll(app: App):
            SEEN.append(time.monotonic())
            await asyncio.sleep(0.06)
            if len(SEEN) == 4: app.stop()
    """)
    app.run("serve")
    assert 0.29 < module.SEEN[3] - module.SEEN[0] < 0.4


def test_a_worker_whose_needs_cannot_be_met_stops_the_app(make):
    app, module = make(SERVER, "@worker(every=1)\ndef poll(port: int): ...")
    with pytest.raises(TypeError, match="'port'"):
        app.run("serve")
    assert module.SEEN[-1] == "closed"


def test_the_round_that_has_begun_is_finished_and_a_waiting_one_is_not(make):
    app, module = make("""
        @worker(every=60)
        async def poll(app: App):
            app.stop()
            await asyncio.sleep(0.1)
            SEEN.append("finished")
        @worker
        async def waits(): await asyncio.Event().wait()
    """)
    began = time.monotonic()
    app.run("serve")
    assert module.SEEN == ["finished"]
    assert time.monotonic() - began < 2


def test_a_worker_waits_for_what_is_only_out_of_reach(make):
    app, module = make("""
        from collections.abc import AsyncIterator
        from kubed.core import App, Unavailable, provide, worker
        SEEN = []
        class Sdk: ...
        @provide
        async def sdk() -> AsyncIterator[Sdk]:
            SEEN.append("try")
            if len(SEEN) < 3: raise Unavailable("it is down")
            yield Sdk()
            SEEN.append("closed")
        @worker(every=0.01)
        def poll(sdk: Sdk, app: App): SEEN.append("round"); app.stop()
        """)
    assert app.run("serve") == 0
    assert module.SEEN == ["try", "try", "try", "round", "closed"]


def test_a_modules_worker_does_not_start(written, make):
    written.load("plug", "from kubed.core import worker\n@worker\ndef spin(): ...")
    with pytest.raises(LookupError, match="nothing to serve"):
        make()[0].run("serve")


def test_a_foreseen_failure_is_a_line_once_and_a_line_when_it_works_again(make, caplog):
    app, _ = make("""
        from kubed.core import Denied, Unavailable
        @worker(every=0.001)
        def poll(app: App):
            SEEN.append(1)
            n = len(SEEN)
            if n in (2, 4, 6): raise Unavailable(f"no answer, try {n}", detail="host")
            if n in (3, 5): raise Denied(f"not today, {n}")
            if n == 8: app.stop()
    """)
    caplog.set_level("INFO", logger="kubed.core")
    app.run("serve")
    said = [
        (record.getMessage(), record.exc_info and str(record.exc_info[1]))
        for record in caplog.records
    ]
    assert said[1:4] == [
        ("a round of the worker poll failed", "no answer, try 2"),
        ("a round of the worker poll failed", "not today, 3"),
        ("poll works again, after 5 rounds", None),
    ]


# -- the time limit (RULE-46) ----------------------------------------------------------


def test_what_hangs_is_cut_off_and_the_rest_still_closes(make):
    app, module = make(
        """
        class Stuck: ...
        @provide
        async def stuck(feed: Feed) -> AsyncIterator[Stuck]:
            yield Stuck()
            await asyncio.Event().wait()
        @hook(Stopping)
        async def forever(): await asyncio.Event().wait()
        @command
        def go(stuck: Stuck): ...
        """,
        stop_within=1.0,
    )
    began = time.monotonic()
    with pytest.raises(ExceptionGroup, match="Stopping"):
        app.run("go")
    assert module.SEEN == ["open", "closed"]
    assert time.monotonic() - began < 1


def test_a_transient_that_nobody_ended_is_closed_in_time_too(make):
    app, module = make(
        """
        class Lease: ...
        @provide(lifetime="transient")
        async def lease(feed: Feed) -> AsyncIterator[Lease]:
            yield Lease()
            await asyncio.Event().wait()
        @command
        async def go(app: App):
            await asyncio.create_task(app.container.resolve(Lease), context=contextvars.Context())
        """,
        stop_within=1.0,
    )
    with pytest.raises(TimeoutError, match="Lease took too long to stop"):
        app.run("go")
    assert module.SEEN == ["open", "closed"]


def test_a_server_that_cannot_be_told_ends_in_time(make):
    app, module = make(
        """
        @provide(symbol=Server)
        class Deaf(Server):
            def __init__(self, feed: Feed): ...
            async def serve(self): await asyncio.Event().wait()
            async def stop(self): await asyncio.Event().wait()
        @worker(every=60)
        def ends_it(app: App): app.stop()
        """,
        stop_within=0.5,
    )
    with pytest.raises(TimeoutError, match="being answered took too long"):
        app.run("serve")
    assert module.SEEN == ["open", "closed"]


# -- when more than one thing goes wrong -----------------------------------------------


def test_the_commands_own_error_is_the_one_that_comes_out(make, caplog):
    app, module = make("""
        from dataclasses import dataclass
        @dataclass
        class Bad(Exception):  # it has no hash
            why: str
        class Lease: ...
        @provide(lifetime="transient")
        async def lease() -> AsyncIterator[Lease]:
            try: yield Lease()
            finally: raise RuntimeError("from the lease")
        @hook(CommandEnded)
        def after(): raise RuntimeError("from the hook")
        @hook(Stopping)
        def stopping(): raise RuntimeError("from stopping")
        @command
        def go(feed: Feed, lease: Lease): raise Bad("first") from KeyError("its cause")
    """)
    with pytest.raises(module.Bad, match="first") as raised:
        app.run("go")
    assert isinstance(raised.value.__cause__, KeyError)
    assert module.SEEN == ["open", "closed"]
    for where in ("the lease", "the hook", "stopping"):
        assert f"from {where}" in caplog.text


def test_a_server_that_cannot_stop_lets_the_workers_finish(make):
    app, module = make("""
        @provide(symbol=Server)
        class Stuck(Server):
            async def serve(self): await asyncio.Event().wait()
            async def stop(self): raise OSError("cannot stop")
        @worker(every=60)
        async def poll(app: App):
            app.stop()
            await asyncio.sleep(0.05)
            SEEN.append("finished")
    """)
    with pytest.raises(OSError, match="cannot stop"):
        app.run("serve")
    assert module.SEEN == ["finished"]


@pytest.mark.parametrize("where", ["server", "worker", "factory", "hook"])
def test_leaving_from_anywhere_closes_in_order(make, where):
    leaves = dict.fromkeys(("server", "worker", "factory", "hook"), "")
    leaves[where] = "sys.exit(3)"
    app, module = make(f"""
        class Client: ...
        @provide
        async def client(feed: Feed) -> AsyncIterator[Client]:
            {leaves["factory"]}
            yield Client()
            await asyncio.sleep(0.01)
            SEEN.append("client closed")
        @provide(symbol=Server)
        class Mine(Server):
            def __init__(self, client: Client): self.told = asyncio.Event()
            async def serve(self):
                await asyncio.sleep(0.02)
                {leaves["server"]}
                await self.told.wait()
            async def stop(self): self.told.set()
        @worker(every=60)
        async def poll(app: App):
            {leaves["worker"]}
            await asyncio.sleep(0.05)
            SEEN.append("finished")
            app.stop()
        @hook(Stopping)
        def stopping():
            SEEN.append("stopping")
            {leaves["hook"]}
    """)
    if where == "hook":
        with pytest.raises(BaseExceptionGroup) as raised:
            app.run("serve")
        assert raised.value.exceptions[0].code == 3
    else:
        assert app.run("serve") == 3
    assert {
        "server": ["open", "stopping", "finished", "client closed", "closed"],
        "worker": ["open", "stopping", "client closed", "closed"],
        "factory": ["open", "stopping", "closed"],
        "hook": ["open", "finished", "stopping", "client closed", "closed"],
    }[where] == module.SEEN
    assert not app.container.stopping


def test_a_cancellation_that_nobody_asked_for_is_an_error(make):
    app, _ = make("""
        @command
        async def go():
            task = asyncio.create_task(asyncio.sleep(60))
            task.cancel()
            await task
    """)
    with pytest.raises(RuntimeError, match="was cancelled by something"):
        app.run("go")


def test_a_task_that_was_left_behind_opens_nothing_again(make):
    app, module = make("""
        @command
        async def go(app: App, feed: Feed):
            async def late():
                try: await asyncio.sleep(60)
                finally: await app.container.resolve(Feed)
            app.late = asyncio.create_task(late())
            await asyncio.sleep(0)
    """)
    assert app.run("go") == 0
    assert module.SEEN == ["open", "closed"]
    assert "the app is closing" in str(app.late.exception())
    app.stop()
    assert app.run("go") == 0  # it can be used again


@pytest.mark.parametrize("gives", ["0", "None", "-1", "'5'"])
def test_a_time_between_rounds_has_to_be_one(make, gives):
    app, _ = make(f"def pace(): return {gives}\n@worker(every=pace)\ndef poll(): ...")
    with pytest.raises(ValueError, match="every of the worker poll gave"):
        app.run("serve")


@pytest.mark.parametrize(("code", "gives"), [("True", 1), ("False", 0), ("256", 0)])
def test_leaving_gives_the_code_that_python_would(make, capsys, code, gives):
    app, _ = make(f"@command\ndef go(): sys.exit({code})")
    assert app.run("go") == gives
    assert capsys.readouterr().out == ""


def test_a_subclass_is_the_app_too(written):
    module = written.load(
        "acme_app.main",
        """
        from kubed.core import App, command
        class Mine(App): ...
        @command
        def go(one: App, two: Mine): raise SystemExit(5 if one is two else 6)
        """,
    )
    assert module.Mine("acme", file="acme_app.main").run("go") == 5


# -- the main function, which is the app author's ----------------------------------------


@pytest.mark.parametrize(
    ("raised", "code", "said"),
    [
        ("NotFound('there is no agent')", 1, "acme-app: there is no agent\n"),
        ("Invalid('every is above 0')", 2, "acme-app: every is above 0\n"),
        ("Unavailable('no answer', detail='host')", 1, "acme-app: no answer\n  host\n"),
        (
            "ExceptionGroup('some', [NotFound('one'), Denied('two')])",
            1,
            "acme-app: one\n",
        ),
    ],
)
def test_main_catches_what_was_foreseen_and_reports_it(
    make, capsys, raised, code, said
):
    app, _ = make(f"""
        from kubed.core import Denied, Invalid, NotFound, Unavailable
        @command
        def go(): raise {raised}
    """)
    with pytest.raises(KubedError) as caught:
        app.run("go")
    assert app.report(caught.value) == code
    assert capsys.readouterr().err.endswith(said)


def test_a_bug_is_not_reported_but_raised(make):
    with pytest.raises(ValueError, match="a bug"):
        make()[0].report(ValueError("a bug"))


def test_what_serves_reports_in_the_log(make, caplog, capsys):
    app, _ = make("""
        from kubed.core import Unavailable
        @provide(symbol=Server)
        class Mine(Server):
            async def serve(self): raise Unavailable("no answer", detail="host")
            async def stop(self): ...
    """)
    with pytest.raises(KubedError) as caught:
        app.run("serve")
    assert app.report(caught.value) == 1
    assert caplog.messages[-1] == "acme-app ended"
    said = capsys.readouterr().err
    assert said.endswith("acme-app ended: no answer (detail=host)\n")


def test_a_bug_beside_what_was_foreseen_is_a_bug(make):
    app, _ = make("""
        from kubed.core import NotFound
        @command
        def go(): raise ExceptionGroup("some", [NotFound("one"), ValueError("bug")])
    """)
    with pytest.raises(ExceptionGroup):
        app.run("go")


def test_whoever_asks_gets_the_app_and_its_container(make):
    app, module = make("""
        from kubed.core import Container
        @command
        def go(app: App, container: Container): SEEN.append(app.container is container)
    """)
    app.run("go")
    assert module.SEEN == [True]


# -- a whole process, and its signals (RULE-47) ----------------------------------------

PROCESS = """
import logging, os
logging.basicConfig(level="INFO", format="%(message)s")
def say(what): print(what, flush=True)
SEEN = type("Said", (), {"append": staticmethod(say)})()

def main():
    app = App("acme-app", stop_within=1.5)
    try:
        return app.run(sys.argv[1]) if sys.argv[1:] else app.run("serve")
    except KubedError as error:
        return app.report(error)
if __name__ == "__main__":
    sys.exit(main())
"""


@pytest.fixture
def start(tmp_path):
    running = []

    def started(source: str, *args: str) -> subprocess.Popen:
        (tmp_path / "acme.py").write_text(HEAD + textwrap.dedent(source) + PROCESS)
        process = subprocess.Popen(
            [sys.executable, "acme.py", *args],
            cwd=tmp_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        running.append(process)
        return process

    yield started
    for process in running:
        process.kill()
        process.communicate()


def until(process: subprocess.Popen, said: str) -> None:
    for line in process.stdout:
        if line.strip() == said:
            return
    raise AssertionError(f"it ended without saying {said!r}")


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_a_signal_stops_a_real_server_that_finishes_its_answer(start, number):
    process = start("""
        import socket
        @provide(symbol=Server)
        class Lines(Server):
            def __init__(self, feed: Feed):
                self.told, self.busy = asyncio.Event(), 0
            async def serve(self):
                self.server = await asyncio.start_server(self.answer, "127.0.0.1", 0)
                SEEN.append(f"port {self.server.sockets[0].getsockname()[1]}")
                await self.told.wait()
                while self.busy: await asyncio.sleep(0.01)
            async def answer(self, reader, writer):
                self.busy += 1
                await reader.readline()
                SEEN.append("asked")
                await asyncio.sleep(0.3)
                writer.write(b"answer")
                await writer.drain()
                writer.close()
                self.busy -= 1
            async def stop(self):
                self.server.close()
                self.told.set()
    """)
    port = next(line for line in process.stdout if line.startswith("port"))
    with socket.create_connection(("127.0.0.1", int(port.split()[1]))) as asks:
        asks.sendall(b"?\n")
        until(process, "asked")
        process.send_signal(number)
        assert asks.recv(100) == b"answer"
    said, _ = process.communicate(timeout=10)
    assert f"acme-app is stopping: on {number.name}" in said
    *_, closed, last = said.splitlines()
    assert closed == "closed" and "acme-app has stopped" in last
    assert process.returncode == 0


def test_a_second_signal_ends_it_at_once(start):
    process = start("""
        @hook(Stopping)
        async def forever():
            SEEN.append("stopping")
            await asyncio.sleep(60)
        @worker
        async def waits():
            SEEN.append("up")
            await asyncio.sleep(60)
    """)
    until(process, "up")
    process.send_signal(signal.SIGTERM)
    until(process, "stopping")
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=1) == 128 + signal.SIGTERM


def test_a_signal_while_things_are_built_closes_them_and_runs_nothing(start):
    process = start(
        """
        class Slow: ...
        @provide
        async def slow(feed: Feed) -> Slow:
            SEEN.append("building")
            await asyncio.sleep(60)
        @command
        def go(slow: Slow): SEEN.append("ran")
    """,
        "go",
    )
    until(process, "building")
    process.send_signal(signal.SIGTERM)
    said, _ = process.communicate(timeout=10)
    assert said.endswith("closed\n")
    assert "ran" not in said
    assert process.returncode == 128 + signal.SIGTERM


def test_a_signal_while_the_loop_is_held_up_still_keeps_the_command_from_running(start):
    process = start(
        """
        class Slow: ...
        @provide
        def slow(feed: Feed) -> Slow:
            SEEN.append("building")
            time.sleep(0.3)
            return Slow()
        @command
        def go(slow: Slow): SEEN.append("ran")
        """,
        "go",
    )
    until(process, "building")
    process.send_signal(signal.SIGTERM)
    said, _ = process.communicate(timeout=10)
    assert "ran" not in said
    assert process.returncode == 128 + signal.SIGTERM


def test_the_time_counts_from_the_signal_and_not_from_when_the_loop_sees_it(start):
    process = start("""
        @hook(Stopping)
        async def forever(): await asyncio.Event().wait()
        @worker
        async def holds(feed: Feed):
            SEEN.append("held")
            time.sleep(0.9)
            await asyncio.Event().wait()
    """)
    until(process, "held")
    process.send_signal(signal.SIGTERM)
    said, _ = process.communicate(timeout=10)
    assert "closed" in said
    assert "hasn't stopped" not in said


def test_a_signal_while_a_worker_is_built_lets_no_round_begin(start):
    process = start("""
        class Slow: ...
        @provide
        async def slow(feed: Feed) -> Slow:
            SEEN.append("building")
            await asyncio.sleep(0.3)
            return Slow()
        @worker(every=60)
        def poll(slow: Slow): SEEN.append("ran")
    """)
    until(process, "building")
    process.send_signal(signal.SIGTERM)
    said, _ = process.communicate(timeout=10)
    assert "ran" not in said
    assert said.splitlines()[-2] == "closed"
    assert process.returncode == 0


def test_a_bug_keeps_its_traceback_and_a_foreseen_error_has_none(start):
    source = """
        from kubed.core import Unavailable
        class Client: ...
        @provide
        def client() -> Client: raise Unavailable("no answer", detail="router:443")
        @command
        def read(client: Client): ...
        @command
        def bug(): return {}["naem"]
    """
    process = start(source, "read")
    said, _ = process.communicate(timeout=10)
    assert said == "acme-app: no answer\n  router:443\n  while building Client\n"
    assert process.returncode == 1
    process = start(source, "bug")
    said, _ = process.communicate(timeout=10)
    assert "Traceback" in said
    assert said.endswith("KeyError: 'naem'\n")
    assert process.returncode == 1


def test_a_bug_under_a_foreseen_error_is_shown_with_its_place(start):
    process = start(
        """
        from kubed.core import NotFound
        @command
        def read():
            try: {}["naem"]
            except KeyError: raise NotFound("there is no agent")
        """,
        "read",
    )
    said, _ = process.communicate(timeout=10)
    first, cause = said.splitlines()
    assert first == "acme-app: there is no agent"
    assert cause.startswith("  caused by KeyError: 'naem' (")
    assert "acme.py:" in cause


def test_a_thread_that_waits_for_input_does_not_outlive_the_limit(start):
    process = start("""
        import threading
        @worker
        async def waits():
            threading.Thread(target=time.sleep, args=(60,)).start()
            SEEN.append("up")
            await asyncio.sleep(60)
    """)
    until(process, "up")
    began = time.monotonic()
    process.send_signal(signal.SIGTERM)
    said, _ = process.communicate(timeout=10)
    assert "acme-app hasn't stopped after 1.5 s" in said
    assert time.monotonic() - began < 4


def test_a_signal_that_does_not_end_the_wait_of_the_loop_is_heard(start):
    """As one that comes in the moment before the loop begins to wait."""
    process = start("""
        import signal, threading
        def hit():
            time.sleep(0.3)
            SEEN.append("sent")
            signal.pthread_kill(threading.get_ident(), signal.SIGTERM)
        @worker
        async def waits():
            threading.Thread(target=hit).start()
            await asyncio.sleep(60)
    """)
    until(process, "sent")
    process.communicate(timeout=5)
    assert process.returncode == 0


def test_a_loop_that_is_held_up_still_ends_in_time(start):
    process = start("""
        @worker
        def holds():
            SEEN.append("held")
            time.sleep(60)
    """)
    until(process, "held")
    began = time.monotonic()
    process.send_signal(signal.SIGTERM)
    said, _ = process.communicate(timeout=10)
    assert "acme-app hasn't stopped after 1.5 s" in said
    assert process.returncode == 1
    assert time.monotonic() - began < 4


def test_what_does_not_listen_is_left_behind_and_the_rest_still_closes(start):
    process = start(
        """
        class Deaf: ...
        @provide
        async def deaf(feed: Feed) -> AsyncIterator[Deaf]:
            yield Deaf()
            while True:
                try: await asyncio.sleep(60)
                except asyncio.CancelledError: SEEN.append("deaf")
        @command
        def go(deaf: Deaf): ...
        """,
        "go",
    )
    said, _ = process.communicate(timeout=10)
    assert said.index("deaf") < said.index("closed") < said.index("hasn't stopped")
    assert process.returncode == 1


def test_a_thread_that_never_ends_does_not_keep_the_process(start):
    process = start(
        """
        @command
        async def go():
            asyncio.get_running_loop().run_in_executor(None, time.sleep, 60)
            SEEN.append("gone")
    """,
        "go",
    )
    until(process, "gone")
    assert process.wait(timeout=5) == 1


def test_the_signals_are_given_back(make):
    before = signal.getsignal(signal.SIGTERM)
    app, _ = make("@command\ndef go(): ...")
    app.run("go")
    assert signal.getsignal(signal.SIGTERM) is before


def test_in_another_thread_it_leaves_the_signals_alone(make):
    app, module = make(
        "@command\ndef go(): SEEN.append(signal.getsignal(signal.SIGTERM))"
    )
    before = signal.getsignal(signal.SIGTERM)
    thread = threading.Thread(target=app.run, args=("go",))
    thread.start()
    thread.join()
    assert [before] == module.SEEN


def test_a_script_has_what_lies_beside_it(tmp_path):
    files = {
        "main.py": """
            import sys, commands, shop.own, plug
            from kubed.core import App
            sys.exit(App("tool", autoload=False).run(*sys.argv[1:]))
        """,
        "commands.py": """
            from kubed.core import command
            from station import Station
            @command
            def hello(station: Station): print(type(station).__name__)
        """,
        "station.py": "class Station: ...",
        "shop/__init__.py": "",
        "shop/own.py": """
            from kubed.core import command
            @command
            def sell(): print("sold")
        """,
        "plug.py": """
            from kubed.core import KubedModule, command
            class Plug(KubedModule): ...
            @command
            def theirs(): ...
        """,
    }
    (tmp_path / "shop").mkdir()
    for name, source in files.items():
        (tmp_path / name).write_text(textwrap.dedent(source))

    def run(*words):
        line = [sys.executable, "main.py", *words]
        return subprocess.run(line, cwd=tmp_path, capture_output=True, text=True)

    assert run("hello").stdout == "Station\n"
    assert run("sell").stdout == "sold\n"
    assert (
        "it has schema, serve, hello, sell" in run("theirs").stderr
    )  # it isn't loaded

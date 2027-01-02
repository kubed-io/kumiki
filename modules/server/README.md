# kubed-server

**An interface for an app's server, and the commands that start, stop and serve it.**

Write a class that starts and stops what answers. Your app has the commands `start`, `stop` and
`serve` for it, with what goes around them: the log says what it serves and why it stops, a signal
lets it finish its answers, and a server that you forgot to stop is an error.

Save this as `main.py`. It answers with the server of Python's own [asyncio][]:

```python
import asyncio
import sys

from kubed.core import App
from kubed.server import Server, server


@server
class Hello(Server):
    async def start(self):
        self.busy = set()
        self.listens = await asyncio.start_server(self.answer, "127.0.0.1", 8000)

    async def stop(self):
        self.listens.close()
        if self.busy:
            await asyncio.wait(self.busy)

    async def answer(self, reader, writer):
        self.busy.add(asyncio.current_task())
        await reader.readline()
        writer.write(b"HTTP/1.0 200 OK\r\n\r\nhello\n")
        writer.close()
        self.busy.discard(asyncio.current_task())


app = App("hello", version="1")
sys.exit(app.run(*sys.argv[1:]))
```

```sh
pip install kubed-server
python main.py serve
```

`curl http://127.0.0.1:8000` says `hello` then, and Ctrl+C stops it.

It brings no server of its own. [kubed-http][] has one for [FastAPI][], and brings this with it.

Part of [Kumiki](https://github.com/kubed-io/kumiki), a framework for Python apps.
[The wiki](https://github.com/kubed-io/kumiki/wiki) is the manual.

## License

[MIT](https://github.com/kubed-io/kumiki/blob/main/modules/server/LICENSE)

[asyncio]: https://docs.python.org/3/library/asyncio-stream.html
[FastAPI]: https://fastapi.tiangolo.com/
[kubed-http]: https://github.com/kubed-io/kumiki/tree/main/modules/http

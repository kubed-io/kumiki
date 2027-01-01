# Kumiki

**A Python framework for kubed-io apps: a container, a config, and modules that fit together.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/kubed-io/kumiki/blob/main/LICENSE)

Kumiki is Japanese joinery in which wooden pieces lock together without nails or glue. This is that
idea for [Python][] apps: write your logic once, install the pieces you need, and let the container
join them.

**Kumiki is being designed, and there is nothing to install yet.** [The wiki][wiki] is the design,
[issues][] are open for what you think of it, and [CONTRIBUTING.md][contributing] says how to run
what is here.

![The parts of Kumiki: apps depend on the core, and so does each library](https://raw.githubusercontent.com/wiki/kubed-io/kumiki/assets/kumiki-overview.png)

## 🪵 All that an app is

Make an app, load modules, run commands.

```python
from kubed.core import App, command
from kubed.http import api


@api.get("/hello/{name}")
async def hello(name: str) -> str:
    return f"Hello, {name}"


@command
async def setup() -> None:
    print("the tables are laid")


app = App("shop")          # an app. It loads the modules that are installed

app.run("setup")           # your command
app.run("serve")           # the web server's command, which holds until Ctrl-C
```

[The wiki's front page][wiki] has the rest of it.

## 📖 Read the design

- [What it looks like][looks]: a [1Password][] module and a small app, in full.
- [Specification][spec]: the desired state as models, from a glossary and use cases to the parts and
  the requirements.
- [The plan][plan]: why it is so, what is open and what comes next.

## License

[MIT](https://github.com/kubed-io/kumiki/blob/main/LICENSE)

[1Password]: https://1password.com/
[contributing]: https://github.com/kubed-io/kumiki/blob/main/CONTRIBUTING.md
[issues]: https://github.com/kubed-io/kumiki/issues
[looks]: https://github.com/kubed-io/kumiki/wiki/What-It-Looks-Like
[plan]: https://github.com/kubed-io/kumiki/wiki/2026-12-29-kumiki
[Python]: https://www.python.org/
[spec]: https://github.com/kubed-io/kumiki/wiki/Specification
[wiki]: https://github.com/kubed-io/kumiki/wiki

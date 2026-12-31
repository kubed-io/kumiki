# kubed-http

**HTTP endpoints on FastAPI with their needs filled in, OpenAPI documents, and health probe answers.**

```python
from kubed.http import get


@get("/agents/{name}")
async def agent(name: str, agents: Agents) -> Card:
    return await agents.card(name)
```

`make_app(container)` gives [FastAPI](https://fastapi.tiangolo.com/)'s own app with every such endpoint. The
container fills in `agents`, and the rest comes from the request.

Part of [Kumiki](https://github.com/kubed-io/kumiki), a framework for Python apps.
[The wiki](https://github.com/kubed-io/kumiki/wiki) is the manual.

## License

[MIT](https://github.com/kubed-io/kumiki/blob/main/modules/http/LICENSE)

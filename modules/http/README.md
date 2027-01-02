# kubed-http

**HTTP endpoints on FastAPI with their needs filled in, OpenAPI documents, and health probe answers.**

```python
# hello.py
import sys

from kubed.core import App
from kubed.http import api


class Greeter:
    def greet(self, name: str) -> str:
        return f"Hello, {name}"


@api.get("/hello/{name}")
async def hello(name: str, greeter: Greeter) -> str:
    return greeter.greet(name)


if __name__ == "__main__":
    sys.exit(App("hello", version="1.0").run(*sys.argv[1:]))
```

```sh
python hello.py serve --port 8000
```

```sh
curl http://127.0.0.1:8000/hello/bob
```

`serve` runs [FastAPI](https://fastapi.tiangolo.com/)'s own app on [uvicorn](https://uvicorn.dev/), until it is told
to stop, and then finishes what it had begun. The container fills in `greeter`, and the rest comes from the request.
`/health`, `/started` and `/ready` are there for the
[probes of Kubernetes](https://kubernetes.io/docs/concepts/workloads/pods/probes/), and `@hook("health:ready")` adds a check.
With `AUTH_TOKEN` set, only whoever sends that token gets in, and `@public` opens an endpoint to everybody.
`kubed-http[oidc]` lets people in who signed in with your issuer of
[OpenID Connect](https://openid.net/developers/how-connect-works/).
An error is answered as a problem, as [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) has it.

Part of [Kumiki](https://github.com/kubed-io/kumiki), a framework for Python apps.
[The wiki](https://github.com/kubed-io/kumiki/wiki) is the manual.

## License

[MIT](https://github.com/kubed-io/kumiki/blob/main/modules/http/LICENSE)

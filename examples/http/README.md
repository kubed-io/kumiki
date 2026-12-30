# HTTP example

A hello-world server reached over HTTP, with a token to get in. The code is [app.py](https://github.com/kubed-io/kumiki/blob/alpha/examples/http/app.py).

After the [install](https://github.com/kubed-io/kumiki/blob/alpha/CONTRIBUTING.md#run-the-tests), serve it from the repository's root:

```sh
AUTH_TOKEN=not-a-real-token uv run kubed-example-http --transport http --port 8000
```

Then, in a second terminal:

```sh
curl -H "Authorization: Bearer not-a-real-token" http://127.0.0.1:8000/greetings/Ada
```

The tests are in [test_example_http_server.py](https://github.com/kubed-io/kumiki/blob/alpha/examples/http/tests/test_example_http_server.py).

| Shows | Code | Test |
|---|---|---|
| A route of its own | `@mcp.route("GET", "/greetings/{name}", response=Greeting)` | `test_a_route_needs_the_token` |
| Sign-in with a token | `components=[TokenAuth(), Greeter()]` | `test_a_route_needs_the_token` |
| Who is calling, in a tool | `caller: Inject[Principal]` | `test_a_tool_knows_who_called` |
| The probes, and a component's report on them | `def health(self, section)` | `test_the_probes_need_no_token` |
| The [OpenAPI](https://www.openapis.org/) document at `/openapi.json` | `response=Greeting` | `test_the_openapi_document_describes_the_route` |
| The config's schema at `/config.schema.json` | `@config("greeter")` | `test_the_config_schema_has_the_servers_own_setting` |

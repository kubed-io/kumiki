# MCP example

A hello-world [MCP](https://modelcontextprotocol.io/) server that greets, counts, shouts and naps. The code is [app.py](https://github.com/kubed-io/kumiki/blob/alpha/examples/mcp/app.py).

After the [install](https://github.com/kubed-io/kumiki/blob/alpha/CONTRIBUTING.md#run-the-tests), serve it over HTTP from the repository's
root, and point an MCP client at `http://127.0.0.1:8000/mcp`:

```sh
uv run kubed-example-mcp --transport http --port 8000
```

Without the flags it speaks stdio, for a client that starts it.

The tests are in [test_example_mcp_server.py](https://github.com/kubed-io/kumiki/blob/alpha/examples/mcp/tests/test_example_mcp_server.py).

| Shows | Code | Test |
|---|---|---|
| A tool with something injected, picked from an entry point of the app's own | `greeters: Inject[Implementations[Greeter]]` | `test_greet_uses_the_greeter_an_entry_point_names` |
| A plugin folder: a skill, a command, an agent and a rule | `mcp.add_plugin(Path(__file__).parent / "plugin")` | `test_the_plugin_is_served` |
| A resource library | `mcp.add_library(Jokes())` | `test_the_library_serves_jokes` |
| The store | `await store.update(thing, ...)` | `test_the_store_counts` |
| The inbox | `await inbox.take(me, reader=me)` | `test_the_inbox_forgets_a_note_once_read` |
| The bus | `async with bus.listen("shouts") as shouts` | `test_the_bus_echoes_a_shout` |
| A background task | `@mcp.tool(task=True)` | `test_a_nap_runs_as_a_task` |
| A client that only calls tools, with `?resources=off` | nothing to write | `test_a_client_over_http_that_only_calls_tools` |

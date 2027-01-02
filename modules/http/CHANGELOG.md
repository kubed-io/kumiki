# Changelog

All notable changes to `kubed-http` are listed here, in the format of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

<!--
  These are the release notes: one short line per entry, saying what someone can now do.
  Only ever edit [Unreleased]. The sections below it shipped with a release and never change.
-->

## [Unreleased]

### Added

- An app that loads `http` and nothing that reads its config refuses to serve, and says what to load. Otherwise `AUTH_TOKEN` would go unheard.
- Register an endpoint with `@api.get`, `@api.post`, `@api.put`, `@api.patch` or `@api.delete`, after `from kubed.http import api`, and get FastAPI's own app with all of them from `make_app(container)`. The container fills in what an endpoint needs, a class of your own that nobody registered too.
- Serve your endpoints with `app.run("serve")`. Installing `kubed-http` is all it takes, and an app without an endpoint opens no port. `HOST`, `PORT`, `GRACEFUL_TIMEOUT`, `OPENAPI`, their flags or `server` in the config file set it. No other command loads FastAPI for it.
- Answer while other commands run, from `app.run("start")` to `app.run("stop")`. The port is taken when the server starts, and not when something needs it.
- Stop while requests are running: what has begun is finished, a stream too, and what takes longer than `server.graceful_timeout`, 15 seconds unless you set it, is cut off.
- Put `@api.get` and the others on a method of a class that is in the container, as with `@service`. It can have `@command` and `@mcp.tool` too, and `self` is no part of the document.
- Call `await module.serve(server)` in a command of your own, by needing the `ServerModule` and the `Server` of `kubed-server`, and it finishes what has begun too when the app is told to stop. An endpoint that stops the app calls `run.stop()`.
- Bring endpoints with a module. They count in an app that loaded it, the app's own go before them, and `remove(Endpoint, "GET /metrics")` or `move` are as for anything else. A more exact path is tried first, in whatever file it is.
- Raise `NotFound`, `Denied`, `Conflict`, `Invalid` or `Unavailable`, and whoever asked gets its status and its message as problem details (RFC 9457), and never its detail. FastAPI's own errors have that form too, and so has the document. What fails while something shared is built is a 503 that says nothing.
- Read in the log why an answer was a 500 or more, once. The line for each request is at `LOG_LEVELS=kubed.http.requests=info`, and has the path as its endpoint has it, `/agents/{name}`, so that no token is in it.
- Say by which address your app is reached behind a proxy, with `PUBLIC_URL`, `--public-url` or `server.public_url`, such as `https://weather.example.com`. MCP inside the app answers for that host name then, and not for the local ones alone.
- Say by which other names your app is asked, such as that of its Service in a cluster, with `ALLOWED_HOSTS=flows,*.tools.svc`, `--allowed-hosts` or the list `server.allowed_hosts`.
- Close your app to everybody but its admin with `AUTH_TOKEN`, `--auth-token` or `auth.token`. Whoever sends it as a bearer token gets in, and the rest gets a 401: on every endpoint, route, folder and websocket, whoever put it in. `@public` of `kubed.core` opens one, and the document and the probes stay open. A token behind `file://` is read each time, and `AUTH_PREVIOUS_TOKEN` still works while clients change.
- Read in the OpenAPI document which endpoints are closed and which roles they need, while it is checked who asks. "Authorize" on `/docs` takes the token.
- Find out yourself who asks, with `@api.sign_in` on a function of the request that gives a `Principal` or `None`. It takes the place of the token, at `/mcp` too, and the container fills in what it needs. With a role in it, `@requires("editor")` lets somebody in who is no admin.
- Learn at the start that an app is open. `AUTH_ENABLED=true` doesn't start one without a token, a public address needs a token or `AUTH_ENABLED=false`, and listening for others with neither is a warning.
- Let people sign in with your issuer of OpenID Connect: install `kubed-http[oidc]` and set `OIDC_ISSUER` and `OIDC_AUDIENCE`. Whoever sends a JWT of it that is for your app gets in, as a `Principal` with a name, roles, groups and scopes. `OIDC_ROLES` and `OIDC_SCOPES` say what is needed for that, `OIDC_ADMIN_ROLES` who is an admin, and `OIDC_ROLES_CLAIM` where the roles are, such as `realm_access.roles`. `AUTH_TOKEN` can be set beside it.
- Stand behind a gateway that hands its JWT on in a header of its own, with `OIDC_HEADER=Cf-Access-Jwt-Assertion`. Its signature is checked, and a name that somebody wrote in a header is never believed.
- Have a page from elsewhere refused while nobody is checked, as `/mcp` does: one whose `Origin` isn't the app's own gets a 403, and on `127.0.0.1` a `Host` that isn't known gets a 421. Let pages in, for CORS too, with `ALLOWED_ORIGINS=https://app.example.com`, `--allowed-origins` or the list `server.allowed_origins`.
- Put a route, a middleware or a status for an error of your own in the app before it serves, with `@hook("http:assembling")`.
- Point Kubernetes at `/health`, `/started` and `/ready`, which every app that serves HTTP has. `/ready` asks each worker that was started, each client that is made and wasn't stopped, and your own checks, and the answer is a 200 or a 503 with their names. Why is in the log, once until it changes. `remove(Endpoint, "GET /ready")` takes one away, and your own `@api.get("/ready")` goes before it.
- Answer them in an app with workers and no endpoint, with `app.load("http")`. One that only has `kubed-http` installed still opens no port.
- Declare routes and build their OpenAPI 3.1 document, and answer `/health` and `/ready` from a server's parts, without MCP.

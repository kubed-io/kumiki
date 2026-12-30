# CLI example

A hello-world app for the command line. It greets, and refuses to greet nobody. The code is
[app.py](https://github.com/kubed-io/kumiki/blob/alpha/examples/cli/app.py).

After the [install](https://github.com/kubed-io/kumiki/blob/alpha/CONTRIBUTING.md#run-the-tests), run it from the repository's root:

```sh
uv run kubed-example-cli greet --config-file examples/cli/config.yaml
uv run kubed-example-cli check --config-file examples/cli/config.yaml --greeting Ahoy
GREET_PASSWORD=env://SECRET_WORD SECRET_WORD=swordfish uv run kubed-example-cli greet
uv run kubed-example-cli schema
```

The tests are in [test_example_cli_commands.py](https://github.com/kubed-io/kumiki/blob/alpha/examples/cli/tests/test_example_cli_commands.py).

| Shows | Code | Test |
|---|---|---|
| A command a component brings | `commands: ClassVar = {"greet": ...}` | `test_greet_with_nothing_set_uses_the_defaults` |
| A file, env vars, flags and defaults, and `check` | `Field("world", env="GREET_NAME", arg="--name")` | `test_a_flag_beats_an_env_var_which_beats_the_file` |
| A masked secret read from `env://` | `password: SecretStr \| None` | `test_a_password_can_point_at_an_env_var_and_stays_masked` |
| A secret read from `file://` | `get_secret_value()` | `test_a_password_can_point_at_a_file` |
| `schema` | nothing to write | `test_schema_describes_the_setting` |
| A config error exits 2 | nothing to write | `test_a_config_error_exits_2` |
| A refusal exits with its own code | `raise Refused(..., code=3)` | `test_a_refusal_exits_with_its_own_code` |

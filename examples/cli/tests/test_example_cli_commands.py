"""The CLI example, run as a user runs it: its console script, in a subprocess."""

import json
import os
import subprocess
import sys
from pathlib import Path

APP = str(Path(sys.executable).parent / "kubed-example-cli")
CONFIG = str(Path(__file__).parent.parent / "config.yaml")
OURS = ("CONFIG_FILE", "GREETING", "GREET_NAME", "GREET_PASSWORD", "GREET_PUNCTUATION")


def run(*args, **env):
    environ = {k: v for k, v in os.environ.items() if k not in OURS}
    return subprocess.run(
        [APP, *args],
        env=environ | env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_greet_with_nothing_set_uses_the_defaults():
    assert run("greet").stdout == "Hello, world!\n"


def test_a_flag_beats_an_env_var_which_beats_the_file():
    check = run(
        "check",
        "--config-file",
        CONFIG,
        "--greeting",
        "Ahoy",
        GREET_NAME="sailor",
    )

    assert 'greeter.greeting="Ahoy" (arg --greeting)' in check.stdout
    assert 'greeter.name="sailor" (env GREET_NAME)' in check.stdout
    assert f'greeter.punctuation="." (file {CONFIG})' in check.stdout


def test_a_password_can_point_at_an_env_var_and_stays_masked():
    env = {"GREET_PASSWORD": "env://SECRET_WORD", "SECRET_WORD": "swordfish"}

    check = run("check", **env)
    greet = run("greet", **env)

    assert "greeter.password=*** (env GREET_PASSWORD)" in check.stdout
    assert "swordfish" not in check.stdout + greet.stdout
    assert "Your password has 9 letters." in greet.stdout


def test_a_password_can_point_at_a_file(tmp_path):
    secret = tmp_path / "password"
    secret.write_text("sesame")

    greet = run("greet", GREET_PASSWORD=f"file://{secret}")

    assert "Your password has 6 letters." in greet.stdout


def test_schema_describes_the_setting():
    schema = json.loads(run("schema").stdout)

    assert "greeting" in schema["$defs"]["GreeterSettings"]["properties"]


def test_a_config_error_exits_2():
    check = run("check", "--volume", "11")

    assert check.returncode == 2
    assert "--volume" in check.stderr


def test_a_refusal_exits_with_its_own_code():
    greet = run("greet", GREET_NAME="nobody")

    assert greet.returncode == 3
    assert "there is nobody to greet" in greet.stderr

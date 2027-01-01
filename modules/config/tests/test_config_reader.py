"""A field that is one value, and the function that reads a text into it."""

from __future__ import annotations

import subprocess
import sys

import pytest
from pydantic import SecretStr

from kubed.config import Config, ConfigError, Field, Key, Reader
from kubed.config.masking.quoted import _unquoted

pytestmark = pytest.mark.unit


def split(text: str) -> list[str]:
    return text.split(",")


def quotes(text: str) -> str:
    raise ValueError(f"{text!r} is wrong")


def names(**given) -> Key:
    return Key("names", list[str], [], marks=[Reader(split)], **given)


def test_a_text_from_any_source_is_read_and_then_checked():
    assert names().read(environ={"NAMES": "a,b"}).value == ["a", "b"]
    assert names().read(environ={}, flags={"--names": "c"}).value == ["c"]
    assert names().read({"names": "d,e"}, environ={}).value == ["d", "e"]
    assert names().read({"names": ["f,g"]}, environ={}).value == ["f,g"]
    numbers = Key("n", list[int], marks=[Reader(split)])
    with pytest.raises(ConfigError, match=r"n\[1\] \(env N\): Input should be a valid"):
        numbers.read(environ={"N": "1,x"})


def test_neither_a_default_nor_what_code_gives_is_a_text():
    key = Key("x", str, "-", marks=[Reader(quotes)], validate_default=False)
    assert key.read(environ={}).value == "-"
    sets = {at: given for at, (given, _) in key.set_by_code((), "a").items()}
    assert key.read(environ={"X": "b"}, code=sets).value == "a"


def test_its_error_names_what_sets_it():
    with pytest.raises(ConfigError) as failed:
        Key("x", str, marks=[Reader(quotes)]).read(environ={"X": "a"})
    assert str(failed.value).splitlines()[1:] == [
        "  x (env X): 'a' is wrong. It is set by X, --x, or x in the config file"
    ]


@pytest.mark.parametrize("kind", [str, SecretStr])
def test_no_error_quotes_a_secret(kind, tmp_path):
    key = Key("x", kind, marks=[Reader(quotes)], sensitive=True, references=True)
    (tmp_path / "x").write_text("from-a-file")
    for text in ("s3cret-text", f"file://{tmp_path}/x"):
        with pytest.raises(ConfigError, match=r"\*\*\*' is wrong") as failed:
            key.read(environ={"X": text})
        assert "s3cret" not in str(failed.value) and "from-a" not in str(failed.value)
    assert "default" not in Key("x", str, "s3cret", sensitive=True).schema()
    assert Key("x", str, "s3cret", sensitive=True).parts[0].default is None


def test_a_model_with_a_reader_has_no_names_in_it():
    class Inner(Config):
        a: int = Field(1, env="A")

    key = Key("x", Inner, {}, marks=[Reader(lambda text: {"a": int(text)})])
    assert [each.path for each in key.parts] == ["x"]
    assert key.read(environ={"X": "3", "A": "9"}).value.a == 3


def test_a_name_that_pydantic_has_a_method_of():
    for name in ("copy", "json", "schema", "validate"):
        key = Key(name, int, 1)
        assert key.read(environ={name.upper(): "2"}).value == 2
        assert key.read({name: 3}, environ={}).value == 3
        assert key.schema()["env"] == name.upper()


def test_what_a_sentence_quotes():
    assert _unquoted("'user:pass1234' and pass1234", ["user:pass1234"]) == (
        "'***' and ***"
    )
    assert _unquoted("ab is no cab", ["ab"]) == "*** is no cab"
    assert _unquoted("less than interval, 'hunt'", ["hunter2"]) == (
        "less than interval, '***'"
    )
    assert _unquoted("xhunter2x abcdefghi", ["hunter2", "0abcdefgh0"]) == "x***x ***i"
    assert _unquoted("nothing of it", ["s3cret", ""]) == "nothing of it"


def test_what_needs_no_pydantic():
    code = (
        "import sys, kubed.config.plain.parts, kubed.config.plain.names\n"
        "import kubed.config.masking.quoted\n"
        "assert 'pydantic' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True)

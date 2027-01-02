"""The model of pydantic's that checks a setting, which nobody else has to see.

Each class of settings has one behind it, and so has each of its places where an app
said something again. What comes out of it is put together as the class's own.
"""

from __future__ import annotations

import threading
import typing
from collections.abc import Callable, Mapping
from types import GenericAlias
from typing import Annotated, Any
from weakref import WeakKeyDictionary

from pydantic import BaseModel, ConfigDict, create_model
from pydantic.errors import PydanticSchemaGenerationError

from kubed.core.errors import Miswired
from kubed.core.settings.definition import LIMITS, UNSAID, flags_of
from kubed.core.settings.fields import (
    Changes,
    Path,
    Said,
    class_in,
    doc_of,
    fields_of,
    has_settings,
    is_secret,
    is_setting_class,
)
from kubed.core.settings.files import File
from kubed.core.settings.make import Needs, put_together, rebuilt, taken_apart
from kubed.core.settings.secret import real

from .. import Config, Field, Key
from ..sections.field import Reader, _AsItIs


class _Model(Config):
    """The base of each."""

    model_config = ConfigDict(protected_namespaces=())


_BEHIND = "__kubed_behind__"  # on a model: the class that it is of, and its names
_MODELS: WeakKeyDictionary[type, type[BaseModel]] = WeakKeyDictionary()
# Those that are being made, each by the name that it has meanwhile.
_MAKING = threading.RLock()
_UNDER_WAY: dict[type, str] = {}
_DONE: dict[str, type[BaseModel]] = {}


def key_of(name: str, said: Said, changes: Changes) -> Key:
    """The ``Key`` that reads the setting ``name``."""
    kind, field, marks = _field(said, changes, name)
    if class_in(said.type) is not None and not marks:
        # Each of its settings has its own.
        field = {k: v for k, v in field.items() if k not in ("env", "arg")}
    return Key(name, kind, marks=marks, **field)


def _field(
    said: Said, changes: Changes, where: str
) -> tuple[Any, dict[str, Any], list[Any]]:
    """The type of a setting as pydantic checks it, what its field is made with, and
    what stands beside the type."""
    kind, how = said
    read = how.get("read")
    if isinstance(read, File):
        read = read.for_a(kind)
    field: dict[str, Any] = {k: how[k] for k in _ALIKE if k in how}
    if isinstance(arg := field.get("arg"), str):
        field["arg"] = flags_of(arg)[1]  # a short one is for the line alone
    if how.get("sensitive") and not is_secret(Said(kind, {})):
        field.setdefault("references", True)
    marks: list[Any] = [Reader(read)] if read else []
    if not marks and _is_a_model(kind):
        marks = [Reader()]  # what pydantic's own model has in it has no names
    field["validate_default"] = True
    inner = class_in(kind)
    if (default := how.get("default", UNSAID)) is not UNSAID:
        field["default"] = taken_apart(default)
        if read and isinstance(default, str):  # which is no text to be read
            field["validate_default"] = False
    elif (make := how.get("make")) is not None:
        field["default_factory"] = _made_by(make, bool(read))
    elif inner is not None and not read:
        field["default_factory"] = (
            dict  # so that the one in it that is missing is named
        )
    return _as_checked(kind, changes, where), field, marks


_ALIKE = ("doc", "env", "arg", "file", "references", "sensitive", *LIMITS)


def _made_by(make: Callable[[], Any], reads: bool) -> Callable[[], Any]:
    def made() -> Any:
        value = taken_apart(make())
        return _AsItIs(value) if reads else value

    return made


def _is_a_model(kind: Any) -> bool:
    from ..sections.annotations import _model_typed

    return _model_typed(kind) is not None


def model_of(cls: type, changes: Changes) -> Any:
    """The model of ``cls``. While that is being made it is a name, for a class that has
    itself in it."""
    with _MAKING:
        if not changes and cls in _MODELS:
            return _MODELS[cls]
        if not changes and cls in _UNDER_WAY:
            return typing.ForwardRef(_UNDER_WAY[cls])
        if changes:  # which are of one place alone
            return _made(cls, changes)
        first = not _UNDER_WAY
        _UNDER_WAY[cls] = f"{cls.__name__}_{len(_UNDER_WAY)}"
        try:
            _DONE[_UNDER_WAY[cls]] = model = _made(cls, changes)
            if first:
                for each in _DONE.values():
                    each.model_rebuild(_types_namespace=_DONE)
                _MODELS.update({c: _DONE[name] for c, name in _UNDER_WAY.items()})
            return model
        finally:
            if first:
                _UNDER_WAY.clear()
                _DONE.clear()


def _made(cls: type, changes: Changes) -> type[BaseModel]:
    fields, names = {}, {}
    for each, said, more in fields_of(cls, changes):
        kind, field, marks = _field(said, more, f"{cls.__qualname__}.{each}")
        attr = each
        if hasattr(BaseModel, each):  # pydantic's own, so it is called another there
            attr, field["validation_alias"] = f"its_{each}", each
        kind = Annotated[(kind, *marks)] if marks else kind
        fields[attr], names[attr] = (kind, Field(**field)), each
    try:
        model: Any = create_model(
            cls.__name__,
            __base__=_Model,
            __module__=cls.__module__,
            __doc__=doc_of(cls) or None,
            **typing.cast(Any, fields),
        )
    except PydanticSchemaGenerationError as error:
        raise Miswired(
            f"a setting of {cls.__qualname__} has a type that none can have: "
            f"{str(error).splitlines()[0]}"
        ) from None
    setattr(model, _BEHIND, (cls, names))
    return model


def _as_checked(kind: Any, changes: Changes, where: str) -> Any:
    """``kind`` with the model of each class of settings in its place."""
    if is_setting_class(kind):
        return model_of(kind, changes)
    if isinstance(kind, type) and not typing.get_args(kind):
        if has_settings(kind):
            raise Miswired(
                f"{where} is a {kind.__qualname__}, which has settings and isn't one: "
                "put @setting over that class"
            )
        return real(kind)
    if typing.get_origin(kind) is Annotated:
        alone, *more = typing.get_args(kind)
        return Annotated[(_as_checked(alone, changes, where), *more)]
    if hasattr(kind, "__supertype__"):
        found = _as_checked(kind.__supertype__, changes, where)
        return kind if found is kind.__supertype__ else found
    args = typing.get_args(kind)
    if not args or typing.get_origin(kind) is typing.Literal:
        return kind
    alone = class_in(kind) is not None  # as in ``Tls | None``, whose parts are its own
    found = [_as_checked(each, changes if alone else {}, where) for each in args]
    if all(new is each for new, each in zip(found, args, strict=True)):
        return kind
    origin = typing.get_origin(kind)
    from ..plain.annotations import _members

    if _members(kind) is not None:
        return typing.Union[tuple(found)]  # noqa: UP007
    return GenericAlias(typing.cast(type, origin), tuple(found))


def as_its_own(value: Any, needs: Needs, path: Path = ()) -> Any:
    """What was checked, with an object of the author's class for each model in it."""
    if (behind := vars(type(value)).get(_BEHIND)) is None:
        if isinstance(value, Mapping):
            return rebuilt_by_key(value, needs, path)
        at = iter(range(len(value))) if isinstance(value, (list, tuple)) else None
        return rebuilt(
            value,
            lambda one: as_its_own(one, needs, (*path, str(next(at)) if at else "")),
        )
    cls, names = behind
    values = {
        name: as_its_own(getattr(value, attr), needs, (*path, name))
        for attr, name in names.items()
    }
    return put_together(cls, values, needs, path)


def rebuilt_by_key(value: Mapping[Any, Any], needs: Needs, path: Path) -> Any:
    found = {k: as_its_own(v, needs, (*path, str(k))) for k, v in value.items()}
    return value if all(found[k] is v for k, v in value.items()) else found

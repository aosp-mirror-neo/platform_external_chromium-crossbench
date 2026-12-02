# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Stand-ins for Python packages that Pyodide cannot provide.

Crossbench imports many packages at module level that are only needed for
features the Web Runner does not offer (Selenium, psutil, ...). `DummyFinder`
lets those imports succeed by handing out `UniversalDummy` objects, which
accept any attribute access, call or subscript.

Packages that Crossbench really uses get a small working replacement instead:
the other modules of this package. Those are registered with
`register_module`.
"""

import json
import sys
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec
from types import ModuleType
from typing import TYPE_CHECKING, Final, Self

if TYPE_CHECKING:
  from collections.abc import Iterator, Sequence

# Top-level packages whose every import resolves to a dummy.
DUMMY_ROOTS: Final[tuple[str, ...]] = (
  "autotest_lib",
  "colorama",
  "common",
  "googleapiclient",
  "httpx",
  "mcp",
  "mobly",
  "PIL",
  "platformdirs",
  "psutil",
  "pyfakefs",
  "pygments",
  "selenium",
  "snippet_uiautomator",
  "sqlalchemy",
  "uinput",
  "urllib3",
  "websocket",
  "websockets",
  "yaml",
)

# Top-level packages that are real, or that have a working stand-in.
_REAL_ROOTS: Final[tuple[str, ...]] = (
  "numpy",
  "pandas",
  "perfetto",
  "protoc",
  "immutabledict",
  "scipy",
  "tabulate",
)

_DUMMY_EXCEPTION_SUFFIXES: Final[tuple[str, ...]] = (
  "Error",
  "Exception",
  "Warning",
  "NotFound",
  "Forbidden",
  "Unauthorized",
)

_ORIGINAL_JSON_DEFAULT: Final = json.JSONEncoder.default


class DummyException(Exception):
  """Base of the exception classes that dummy modules hand out."""


def _is_protobuf(fullname: str) -> bool:
  return fullname == "google.protobuf" or fullname.startswith(
    "google.protobuf."
  )


def _is_dummy_module_name(fullname: str) -> bool:
  root = fullname.split(".", maxsplit=1)[0]
  is_non_protobuf_google = root == "google" and not fullname.startswith(
    "google.protobuf"
  )
  return root in DUMMY_ROOTS or is_non_protobuf_google


class DummyMeta(type):
  """Metaclass of the dummies: the classes themselves accept anything too.

  A dummy module is a class with this metaclass. Looking up an attribute on
  it creates a nested dummy class, so that `from selenium.webdriver import
  Chrome` and `class Foo(Chrome)` both work.
  """

  def __getattr__(cls, name: str) -> DummyMeta:
    # Names that look like exceptions must be usable in `except` clauses.
    is_exception = name[:1].isupper() and (
      "exceptions" in cls.__name__.split(".")
      or name.endswith(_DUMMY_EXCEPTION_SUFFIXES)
    )
    bases = (DummyException,) if is_exception else (UniversalDummy,)
    subclass = DummyMeta(
      name,
      bases,
      {"__module__": cls.__name__, "__name__": name},
    )
    # Cache the dummy under a name that is only known at run time, so that
    # repeated lookups return the same class.
    setattr(cls, name, subclass)
    module_name = f"{cls.__name__}.{name}"
    if _is_dummy_module_name(module_name):
      # A dummy class stands in for the module.
      # pyrefly: ignore[unsupported-operation]
      sys.modules[module_name] = subclass
    return subclass

  def __instancecheck__(cls, instance: object) -> bool:
    if not type.__subclasscheck__(BaseException, cls) and (
      type.__instancecheck__(DummyMeta, instance)
      or type.__instancecheck__(UniversalDummy, instance)
    ):
      return True
    return super().__instancecheck__(instance)

  def __subclasscheck__(cls, subclass: type) -> bool:
    if not type.__subclasscheck__(BaseException, cls) and (
      type.__instancecheck__(DummyMeta, subclass)
      or (
        isinstance(subclass, type)
        and type.__subclasscheck__(UniversalDummy, subclass)
      )
    ):
      return True
    return super().__subclasscheck__(subclass)

  def __getitem__(cls, item: object) -> DummyMeta:
    del item
    return cls

  def __setitem__(cls, key: object, value: object) -> None:
    del key, value

  def __contains__(cls, item: object) -> bool:
    del item
    return True

  def __iter__(cls) -> Iterator[object]:
    return iter([])

  def __len__(cls) -> int:
    return 0

  def __bool__(cls) -> bool:
    return True

  def __str__(cls) -> str:
    return ""

  def __enter__(cls) -> DummyMeta:
    return cls

  def __exit__(cls, exc_type: object, exc_val: object, exc_tb: object) -> bool:
    del exc_type, exc_val, exc_tb
    return False


class UniversalDummy(metaclass=DummyMeta):
  """An object that accepts any use and returns itself."""

  def __init__(self, *args: object, **kwargs: object) -> None:
    del args, kwargs
    super().__init__()
    self.__path__: list[str] = []
    self.__file__: str = "/dummy.py"

  def __getattr__(self, name: str) -> Self:
    del name
    return self

  def __getitem__(self, item: object) -> Self:
    del item
    return self

  def __setitem__(self, key: object, value: object) -> None:
    del key, value

  def __contains__(self, item: object) -> bool:
    del item
    return True

  def __len__(self) -> int:
    return 0

  def __bool__(self) -> bool:
    return True

  def __int__(self) -> int:
    return 0

  def __float__(self) -> float:
    return 0.0

  def __str__(self) -> str:
    return ""

  def __repr__(self) -> str:
    return "<UniversalDummy>"

  def __call__(self, *args: object, **kwargs: object) -> Self:
    del args, kwargs
    return self

  def __enter__(self) -> Self:
    return self

  def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> bool:
    del exc_type, exc_val, exc_tb
    return False

  def __iter__(self) -> Iterator[object]:
    return iter([])

  def __mro_entries__(self, bases: tuple[type, ...]) -> tuple[type, ...]:
    del bases
    return (UniversalDummy,)


class DummyFinder(MetaPathFinder, Loader):
  """Resolves imports of unavailable packages to dummy modules.

  It is appended to `sys.meta_path`, so it only sees imports that nothing
  else could satisfy.
  """

  def find_spec(
    self,
    fullname: str,
    path: Sequence[str] | None = None,
    target: ModuleType | None = None,
  ) -> ModuleSpec | None:
    del path, target
    if _is_protobuf(fullname):
      return None
    root = fullname.split(".", maxsplit=1)[0]
    if root in _REAL_ROOTS:
      return None
    # The `requests` stand-in is a single module; its submodules are dummies.
    if fullname.startswith("requests.") and fullname != "requests.exceptions":
      return ModuleSpec(fullname, self, is_package=True)
    if root in DUMMY_ROOTS or root == "google":
      return ModuleSpec(fullname, self, is_package=True)
    return None

  # A dummy class stands in for the module.
  def create_module(  # pyrefly: ignore[bad-override]
    self, spec: ModuleSpec
  ) -> DummyMeta:
    module = DummyMeta(
      spec.name,
      (UniversalDummy,),
      {"__module__": spec.name, "__name__": spec.name},
    )
    sys.modules[spec.name] = module  # pyrefly: ignore[unsupported-operation]
    return module

  def exec_module(self, module: ModuleType) -> None:
    del module


def install_finder() -> None:
  """Makes imports of unavailable packages resolve to dummies."""
  sys.meta_path.append(DummyFinder())


def _json_default(self: json.JSONEncoder, o: object) -> object:
  if isinstance(o, (DummyMeta, UniversalDummy)):
    return str(o)
  return _ORIGINAL_JSON_DEFAULT(self, o)


def install_json_support() -> None:
  """Lets `json` serialise dummies, which end up in some result files."""
  json.JSONEncoder.default = _json_default


def register_module(
  fullname: str, is_package: bool = False, **attrs: object
) -> ModuleType:
  """Creates a module with the given attributes and registers it.

  The module also becomes an attribute of its parent, if that is registered,
  as it would after a regular import.
  """
  module = ModuleType(fullname)
  if is_package:
    module.__path__ = []
  vars(module).update(attrs)
  sys.modules[fullname] = module
  if "." not in fullname:
    return module
  parent_name, child_name = fullname.rsplit(".", 1)
  parent = sys.modules.get(parent_name)
  if parent is not None:
    vars(parent)[child_name] = module
  return module

# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Stand-in for the `perfetto` package's trace processor API.

The real package starts a `trace_processor_shell` process and talks to it
over HTTP. Here the page runs `trace_processor.wasm`, and `install()` is
handed the engine that reaches it. There is a single engine, so only one
`TraceProcessor` holds a loaded trace at a time: `BatchTraceProcessor` loads
its traces one after the other.

The class and module names mirror the `perfetto` package.
"""

import gzip
import importlib
import json
import os

# Crossbench's path aliases are not importable yet when this is installed.
import pathlib  # noqa: TID251
from types import ModuleType
from typing import (
  TYPE_CHECKING,
  ClassVar,
  Final,
  Protocol,
  Self,
  runtime_checkable,
)

import pandas as pd

from . import module_stubs

if TYPE_CHECKING:
  from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence

_TRACE_CHUNK_BYTES: Final[int] = 2 * 1024 * 1024

# SQL packages that are always available to queries.
_BUILTIN_SQL_PACKAGE_DIRS: Final[tuple[str, ...]] = (
  "/crossbench/probes/trace_processor/modules/ext",
)
_ADD_SQL_PACKAGE_FLAG: Final[str] = "--add-sql-package"

# The generated protobuf module only becomes importable once the Crossbench
# sources are mounted, which happens after this stand-in is installed.
_TRACE_SUMMARY_PROTO_MODULE: Final[str] = (
  "protos.perfetto.trace_summary.file_pb2"
)

# The real package has its own exception class; Crossbench catches this one.
TraceProcessorException = Exception


@runtime_checkable
class _Readable(Protocol):
  def read(self, size: int = -1, /) -> bytes: ...


@runtime_checkable
class _Resolvable(Protocol):
  def resolve(self) -> list[TraceUriResolver.Result]: ...


class TraceUriResolver:
  class Result:
    def __init__(
      self, trace: object, metadata: dict[str, object] | None = None
    ) -> None:
      self.trace: object = trace
      self.metadata: dict[str, object] = metadata or {}

    @property
    def generator(self) -> Iterator[bytes]:
      return self._chunks()

    def _chunks(self) -> Iterator[bytes]:
      if isinstance(self.trace, (bytes, bytearray, memoryview)):
        yield bytes(self.trace)
        return
      if isinstance(self.trace, _Readable):
        while chunk := self.trace.read(_TRACE_CHUNK_BYTES):
          yield chunk
        return
      yield from _read_trace_file(str(self.trace))


def _read_trace_file(path_str: str) -> Iterator[bytes]:
  if path_str in ("/dev/null", "dev/null"):
    yield b""
    return
  path = pathlib.Path(path_str)
  if not path.exists():
    raise FileNotFoundError(f"Trace file not found: {path_str}")
  opener = gzip.open if path_str.endswith(".gz") else open
  with opener(path, "rb") as f:
    while chunk := f.read(_TRACE_CHUNK_BYTES):
      yield chunk


class PathUriResolver(TraceUriResolver):
  pass


class ResolverRegistry:
  def __init__(self, resolvers: Iterable[object] | None = None) -> None:
    self.resolvers: list[object] = list(resolvers or [])

  def resolve(self, trace: object) -> list[TraceUriResolver.Result]:
    if isinstance(trace, _Resolvable):
      return trace.resolve()
    if isinstance(trace, (list, tuple)):
      out = []
      for item in trace:
        out.extend(self.resolve(item))
      return out
    return [TraceUriResolver.Result(trace)]


def _resolve_trace_items(
  traces: object, registry: ResolverRegistry | None
) -> list[TraceUriResolver.Result]:
  if isinstance(traces, (list, tuple)):
    items = traces
  else:
    items = [traces] if traces is not None else []
  out = []
  for item in items:
    if isinstance(item, TraceUriResolver.Result):
      out.append(item)
    elif isinstance(item, _Resolvable):
      out.extend(item.resolve())
    elif registry:
      out.extend(registry.resolve(item))
    else:
      out.append(TraceUriResolver.Result(item))
  if out:
    return out
  return [TraceUriResolver.Result(traces)] if traces is not None else []


class TraceProcessorConfig:
  def __init__(
    self,
    bin_path: str | None = None,
    resolver_registry: ResolverRegistry | None = None,
    extra_flags: list[str] | None = None,
    add_sql_packages: list[object] | None = None,
    **kwargs: object,
  ) -> None:
    del kwargs
    self.bin_path: str | None = bin_path
    self.resolver_registry: ResolverRegistry | None = resolver_registry
    self.extra_flags: list[str] = extra_flags or []
    self.add_sql_packages: list[object] = add_sql_packages or []


class QueryResultIterator:
  def __init__(
    self,
    cols: Iterable[str],
    rows: Iterable[Sequence[object]],
    metadata: dict[str, object] | None = None,
  ) -> None:
    self.column_names: list[str] = list(cols)
    self.rows: list[Sequence[object]] = list(rows)
    self.row_count: int = len(self.rows)
    self.column_count: int = len(self.column_names)
    self.metadata: dict[str, object] = metadata or {}
    self._idx: int = 0

  def as_pandas_dataframe(self) -> pd.DataFrame:
    if self.row_count == 0:
      df = pd.DataFrame(columns=self.column_names)
    else:
      df = pd.DataFrame(self.rows, columns=self.column_names)
    if isinstance(self.metadata, dict):
      for key, value in self.metadata.items():
        if key not in df.columns:
          df[key] = value  # pyrefly: ignore[unsupported-operation]
    return df

  def __len__(self) -> int:
    return self.row_count

  def __iter__(self) -> Self:
    self._idx = 0
    return self

  def __next__(self) -> ModuleType:
    if self._idx >= self.row_count:
      raise StopIteration
    row_values = self.rows[self._idx]
    self._idx += 1
    # A row is a bare namespace whose attributes are the column values.
    row = ModuleType("_Row")
    vars(row).update(zip(self.column_names, row_values, strict=False))
    return row


def _sql_package_roots(config: TraceProcessorConfig) -> list[object]:
  """Lists the directories named by the config, in registration order."""
  roots: list[object] = list(_BUILTIN_SQL_PACKAGE_DIRS)
  flags = list(config.extra_flags or [])
  for idx, flag in enumerate(flags):
    if flag == _ADD_SQL_PACKAGE_FLAG and idx + 1 < len(flags):
      roots.append(flags[idx + 1])
    elif flag.startswith(f"{_ADD_SQL_PACKAGE_FLAG}="):
      roots.append(flag.split("=", 1)[1])
  roots.extend(config.add_sql_packages or [])
  return roots


def _absolute_path(raw_path: object) -> pathlib.Path:
  # `Path.resolve()` would follow symlinks and so could change the name the
  # package is registered under.
  return pathlib.Path(os.path.abspath(str(raw_path)))  # noqa: PTH100


def _sql_package_dirs(roots: Iterable[object]) -> list[pathlib.Path]:
  """Expands roots to package directories.

  A root holding `.sql` files is a package itself; otherwise each of its
  subdirectories is one.
  """
  package_dirs = []
  for root in roots:
    root_dir = _absolute_path(root)
    if not root_dir.is_dir():
      continue
    entries = sorted(root_dir.iterdir(), key=lambda entry: entry.name)
    has_top_level_sql = any(
      entry.name.endswith(".sql") and entry.is_file() for entry in entries
    )
    if has_top_level_sql:
      package_dirs.append(root_dir)
    else:
      package_dirs.extend(entry for entry in entries if entry.is_dir())
  return package_dirs


def _read_sql_modules(package_dir: pathlib.Path) -> list[dict[str, str]]:
  """Reads a package's `.sql` files as `{name, sql}` records.

  The name is the file's path within the package, dotted and without suffix.
  """
  modules = []
  for directory, _, file_names in package_dir.walk():
    for file_name in sorted(file_names):
      if not file_name.endswith(".sql"):
        continue
      sql_file = directory / file_name
      relative = sql_file.relative_to(package_dir)
      name = str(relative)[: -len(".sql")].replace(os.path.sep, ".")
      modules.append({"name": name, "sql": sql_file.read_text("utf-8")})
  return modules


def _new_trace_summary() -> object:
  module = importlib.import_module(_TRACE_SUMMARY_PROTO_MODULE)
  return module.TraceSummary()


class TraceProcessorEngine(Protocol):
  """The page's trace processor."""

  def tp_reset(self) -> None: ...

  def tp_parse(self, chunk: bytes) -> None: ...

  def tp_finalize(self) -> None: ...

  def tp_register_sql_package(
    self, name: str, modules: Sequence[Mapping[str, str]]
  ) -> None: ...

  def tp_query(self, sql: str) -> str:
    """Returns JSON of `{columns, rows}` or `{error}`."""
    ...


class TraceProcessor:
  QueryResultIterator = QueryResultIterator
  # Set by `install()`.
  engine: ClassVar[TraceProcessorEngine]

  def __init__(
    self,
    trace: object = None,
    config: TraceProcessorConfig | None = None,
    addr: object = None,
    file_path: object = None,
  ) -> None:
    del addr
    self.config: TraceProcessorConfig = config or TraceProcessorConfig()
    self.resolver_registry: ResolverRegistry = (
      self.config.resolver_registry or ResolverRegistry()
    )
    self._metadata: dict[str, object] = {}
    self._sql_packages_registered: bool = False
    self.engine.tp_reset()
    target_trace = trace if trace is not None else file_path
    if target_trace is not None:
      self._load(target_trace)
    self.engine.tp_finalize()
    self._register_sql_packages()

  def _load(self, trace: object) -> None:
    for result in _resolve_trace_items(trace, self.resolver_registry):
      self._metadata = result.metadata or {}
      for chunk in result.generator:
        self.engine.tp_parse(chunk)

  def _register_sql_packages(self) -> None:
    if self._sql_packages_registered:
      return
    registered: set[pathlib.Path] = set()
    for candidate in _sql_package_dirs(_sql_package_roots(self.config)):
      package_dir = _absolute_path(candidate)
      if package_dir in registered or not package_dir.is_dir():
        continue
      registered.add(package_dir)
      modules = _read_sql_modules(package_dir)
      if modules:
        self.engine.tp_register_sql_package(package_dir.name, modules)
    self._sql_packages_registered = True

  def query(self, sql: str) -> QueryResultIterator:
    self._register_sql_packages()
    result = json.loads(self.engine.tp_query(sql))
    if result.get("error"):
      raise TraceProcessorException(
        f"TraceProcessor query error: {result['error']}"
      )
    return QueryResultIterator(
      result.get("columns", []),
      result.get("rows", []),
      metadata=self._metadata,
    )

  def metric(self, metrics: object) -> object:
    """Metrics are not computed here: the summary is always empty."""
    del metrics
    return _new_trace_summary()

  def trace_summary(
    self,
    specs: object = None,
    metric_ids: object = None,
    metadata_query_id: object = None,
  ) -> object:
    """Summaries are not computed here: the summary is always empty."""
    del specs, metric_ids, metadata_query_id
    return _new_trace_summary()

  def __enter__(self) -> Self:
    return self

  def __exit__(self, *args: object) -> bool:
    del args
    self.close()
    return False

  def close(self) -> None:
    pass


class BatchTraceProcessorConfig:
  def __init__(
    self, tp_config: TraceProcessorConfig | None = None, **kwargs: object
  ) -> None:
    # The keyword arguments are passed on as they came.
    self.tp_config: TraceProcessorConfig = tp_config or TraceProcessorConfig(
      **kwargs  # pyrefly: ignore[bad-argument-type]
    )


class BatchTraceProcessor:
  def __init__(
    self,
    traces: object = None,
    config: BatchTraceProcessorConfig | TraceProcessorConfig | None = None,
  ) -> None:
    self.config: BatchTraceProcessorConfig | TraceProcessorConfig = (
      config or BatchTraceProcessorConfig()
    )
    if isinstance(self.config, BatchTraceProcessorConfig):
      self._tp_config: TraceProcessorConfig = self.config.tp_config
    else:
      self._tp_config = self.config
    registry = self._tp_config.resolver_registry or ResolverRegistry()
    self._resolved_traces: list[TraceUriResolver.Result] = _resolve_trace_items(
      traces, registry
    )

  def _map_tp[T](self, fn: Callable[[TraceProcessor], T]) -> list[T]:
    out = []
    for result in self._resolved_traces:
      with TraceProcessor(trace=result, config=self._tp_config) as tp:
        out.append(fn(tp))
    return out

  def query(self, sql: str) -> list[QueryResultIterator]:
    return self._map_tp(lambda tp: tp.query(sql))

  def query_and_flatten(self, sql: str) -> pd.DataFrame:
    frames = [
      df for it in self.query(sql) if not (df := it.as_pandas_dataframe()).empty
    ]
    if not frames:
      return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)

  def metric(self, metrics: object) -> list[object]:
    return self._map_tp(lambda tp: tp.metric(metrics))

  def trace_summary(
    self,
    specs: object = None,
    metric_ids: object = None,
    metadata_query_id: object = None,
  ) -> list[object]:
    return self._map_tp(
      lambda tp: tp.trace_summary(
        specs=specs,
        metric_ids=metric_ids,
        metadata_query_id=metadata_query_id,
      )
    )

  def __enter__(self) -> Self:
    return self

  def __exit__(self, *args: object) -> bool:
    del args
    self.close()
    return False

  def close(self) -> None:
    pass


def install(engine: TraceProcessorEngine) -> None:
  """Installs the stand-in on top of the page's trace processor."""
  TraceProcessor.engine = engine
  trace_processor_api = {
    "TraceProcessor": TraceProcessor,
    "TraceProcessorConfig": TraceProcessorConfig,
    "QueryResultIterator": QueryResultIterator,
    "TraceProcessorException": TraceProcessorException,
  }
  batch_api = {
    "BatchTraceProcessor": BatchTraceProcessor,
    "BatchTraceProcessorConfig": BatchTraceProcessorConfig,
  }
  register = module_stubs.register_module
  register(
    "perfetto",
    is_package=True,
    TraceProcessor=TraceProcessor,
    TraceProcessorConfig=TraceProcessorConfig,
  )
  register("perfetto.trace_processor", is_package=True, **trace_processor_api)
  register("perfetto.trace_processor.api", **trace_processor_api)
  register(
    "perfetto.trace_uri_resolver",
    is_package=True,
    TraceUriResolver=TraceUriResolver,
    PathUriResolver=PathUriResolver,
    ResolverRegistry=ResolverRegistry,
  )
  register(
    "perfetto.trace_uri_resolver.resolver", TraceUriResolver=TraceUriResolver
  )
  register("perfetto.trace_uri_resolver.path", PathUriResolver=PathUriResolver)
  register(
    "perfetto.trace_uri_resolver.registry", ResolverRegistry=ResolverRegistry
  )
  register("perfetto.batch_trace_processor", is_package=True, **batch_api)
  register("perfetto.batch_trace_processor.api", **batch_api)

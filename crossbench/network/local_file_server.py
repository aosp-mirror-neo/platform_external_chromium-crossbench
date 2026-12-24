# Copyright 2023 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import contextlib
import email.parser
import http.server
import json
import logging
import os
import threading
from typing import (
  TYPE_CHECKING,
  Final,
  Iterator,
  Mapping,
  NamedTuple,
  Self,
  override,
)

from immutabledict import immutabledict

from crossbench import exception
from crossbench.network.base import Network
from crossbench.parse import ObjectParser
from crossbench.plt.port_manager import PortForwardException

if TYPE_CHECKING:
  from crossbench import path as pth
  from crossbench import plt
  from crossbench.network.traffic_shaping.base import TrafficShaper
  from crossbench.runner.groups.session import BrowserSessionRunGroup

_DEFAULT_HOST: Final[str] = "localhost"
_DEFAULT_PORT: Final[int] = 8000


class HostPort(NamedTuple):
  host: str = _DEFAULT_HOST
  port: int = _DEFAULT_PORT


# List of known headers that are served by the default HTTPServer and might
# be accidentally overridden by provided extra headers.
_CONFLICTING_EXTRA_HEADERS: Final[frozenset[str]] = frozenset(
  header.lower()
  for header in (
    "Content-Type",
    "Content-Length",
    "Last-Modified",
    "Server",
    "Date",
    "Connection",
    "Location",
  )
)

# Enable cross-origin isolation for high-precision timers and explicit caching
# (matching chromium-workloads.web.app) so freshly unpacked static benchmarks
# do not fall back to RFC 9110 heuristic freshness and trigger HTTP 304
# revalidations mid-run.
# This can be overridden by providing a custom HEADERS or HEADERS.txt file in
# the served directory.
_DEFAULT_HEADERS: Final[immutabledict[str, str]] = immutabledict(
  {
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Embedder-Policy": "require-corp",
    "Cache-Control": "max-age=3600",
  }
)


class CustomHeadersRequestHandler(http.server.SimpleHTTPRequestHandler):
  # Enable HTTP keep-alive so browsers reuse sockets across requests.
  protocol_version = "HTTP/1.1"

  @classmethod
  def bind(
    cls,
    server_dir: pth.LocalPath,
    extra_headers: Mapping[str, str],
  ) -> type[CustomHeadersRequestHandler]:
    # Use a temporary class to bind arguments.
    class BoundDirectoryRequestHandler(CustomHeadersRequestHandler):
      def __init__(self, *args, **kwargs) -> None:
        super().__init__(
          *args,
          directory=os.fspath(server_dir),
          extra_headers=extra_headers,
          **kwargs,
        )

    return BoundDirectoryRequestHandler

  def __init__(
    self,
    *args,
    directory: str | None = None,
    extra_headers: Mapping[str, str] | None = None,
    **kwargs,
  ) -> None:
    self._extra_headers: Final[immutabledict[str, str]] = immutabledict(
      extra_headers or {}
    )
    super().__init__(*args, directory=directory, **kwargs)

  @property
  def extra_headers(self) -> immutabledict[str, str]:
    return self._extra_headers

  @override
  def end_headers(self) -> None:
    if self._extra_headers:
      self._send_custom_headers()
    super().end_headers()

  def _send_custom_headers(self) -> None:
    for key, value in self._extra_headers.items():
      self.send_header(key, value)


class LocalThreadingHTTPServer(http.server.ThreadingHTTPServer):
  """Threaded HTTP server with a larger listen backlog so bursts of concurrent
  browser connections (e.g. Chrome's 6 sockets per origin) do not overflow the
  default listen(5) accept queue and trigger TCP RSTs on macOS."""

  # Match Python's socket.listen() default and macOS SOMAXCONN (128).
  request_queue_size = 128
  daemon_threads = True
  block_on_close = False


class LocalFileNetwork(Network):
  def __init__(
    self,
    path: pth.LocalPath,
    url: str | None = None,
    traffic_shaper: TrafficShaper | None = None,
    browser_platform: plt.Platform | None = None,
  ) -> None:
    super().__init__(traffic_shaper, browser_platform)
    self._path: Final[pth.LocalPath] = path
    host_port = self._parse_url(url)
    self._host: Final[str] = host_port.host
    self._port: int = host_port.port
    # TODO: support custom headers via command line
    self._extra_headers: Final[immutabledict[str, str]] = (
      self._try_parse_headers()
    )
    if self._extra_headers:
      self._validate_extra_headers()

  @property
  @override
  def is_local_file_server(self) -> bool:
    return True

  @property
  def path(self) -> pth.LocalPath:
    return self._path

  @property
  def extra_headers(self) -> immutabledict[str, str]:
    return self._extra_headers

  def _parse_url(self, url: str | None) -> HostPort:
    if not url:
      return HostPort()
    parsed_url = ObjectParser.url(url)
    host: str = parsed_url.hostname or _DEFAULT_HOST
    port: int = _DEFAULT_PORT
    if parsed_url.port is not None:
      port = parsed_url.port
    return HostPort(host, port)

  def _try_parse_headers(self) -> immutabledict[str, str]:
    for name in ("HEADERS", "HEADERS.txt"):
      header_file = self._path / name
      if header_file.exists():
        return self._read_headers_file(header_file)
    return _DEFAULT_HEADERS

  def _read_headers_file(
    self, header_file: pth.LocalPath
  ) -> immutabledict[str, str]:
    # Reuse python's email message library to parse headers
    message = email.parser.BytesParser().parsebytes(header_file.read_bytes())
    return immutabledict(message.items())

  def _validate_extra_headers(self) -> None:
    for key, value in self._extra_headers.items():
      if key.lower() in _CONFLICTING_EXTRA_HEADERS:
        logging.error(
          "BROWSER Network: Extra header overrides server defaults: '%s: %s'",
          key,
          value,
        )

  @contextlib.contextmanager
  @override
  def open(self, session: BrowserSessionRunGroup) -> Iterator[Self]:
    with super().open(session):
      with self._open_local_file_server():
        # TODO: properly hook up traffic shaper for the local http server
        with self._traffic_shaper.open(self, session):
          with self._forward_ports(session):
            yield self

  @contextlib.contextmanager
  def _open_local_file_server(self) -> Iterator[None]:
    # TODO: write request log file to session results folder.
    # TODO: support  https server using SSLContext.wrap_socket(httpd.socket)
    request_handler_cls = CustomHeadersRequestHandler.bind(
      self._path, self._extra_headers
    )
    with exception.annotate(
      f"Starting fileserver on {self.host}:{self.http_port}"
    ):
      server = LocalThreadingHTTPServer(
        (self._host, self._port), request_handler_cls
      )
    with self._server_thread(server):
      logging.info(
        "%s custom host=%s, port=%s",
        type(self).__name__,
        self.host,
        self.http_port,
      )
      yield

  @contextlib.contextmanager
  def _server_thread(self, server: http.server.HTTPServer) -> Iterator[None]:
    with server:
      server_thread = threading.Thread(target=server.serve_forever)
      server_thread.daemon = True
      server_thread.start()
      self._port = server.server_port
      try:
        yield
      finally:
        server.shutdown()
        server_thread.join()

  @contextlib.contextmanager
  def _forward_ports(self, session: BrowserSessionRunGroup) -> Iterator[None]:
    browser_platform = session.browser_platform
    if not browser_platform.is_remote:
      yield
      return
    if not browser_platform.supports_reverse_port_forwarding:
      raise PortForwardException(
        f"{browser_platform} does not support reverse port forwarding, "
        f"the local file server on {self.host_platform} is not reachable "
        "from the browser. Use a live network / hosted URL instead."
      )
    ports = browser_platform.ports
    logging.info(
      "REMOTE PORT FORWARDING: %s <= %s", self.host_platform, browser_platform
    )
    # TODO: make ports configurable
    ports.reverse_forward(self._port, self._port)
    try:
      yield
    finally:
      ports.stop_reverse_forward(self._port)

  @property
  @override
  def http_port(self) -> int | None:
    return self._port

  @property
  @override
  def https_port(self) -> int | None:
    # TODO: support https locally
    return None

  @property
  @override
  def host(self) -> str | None:
    return self._host

  @override
  def __str__(self) -> str:
    extra_headers_str = ""
    if self._extra_headers:
      formatted_headers = json.dumps(dict(self._extra_headers))
      extra_headers_str = f" extra_headers={formatted_headers}"
    return (
      f"LOCAL(path={self._path}, "
      f"speed={self.traffic_shaper}{extra_headers_str})"
    )

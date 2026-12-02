# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Stand-in for the `requests` package.

Pyodide cannot open sockets, so GET requests go through the page, which
fetches the URL and hands back the status and body. Nothing else is supported.
"""

import functools
import json
import sys
from types import ModuleType
from typing import TYPE_CHECKING, TypedDict

from . import module_stubs

if TYPE_CHECKING:
  from collections.abc import Callable


class HttpReply(TypedDict):
  """What the page answers to a GET request."""

  status: int
  text: str


class RequestException(Exception):
  pass


class HTTPError(RequestException):
  pass


class Response:
  def __init__(self, url: str, status_code: int, text: str) -> None:
    self.url: str = url
    self.status_code: int = int(status_code)
    self.text: str = text
    self.content: bytes = text.encode("utf-8")

  def json(self) -> object:
    return json.loads(self.text)

  def raise_for_status(self) -> None:
    if self.status_code >= 400:
      raise HTTPError(f"HTTP {self.status_code} for url: {self.url}")


def _get(
  http_get: Callable[[str], HttpReply],
  url: object,
  timeout: object = None,
  **kwargs: object,
) -> Response:
  del timeout, kwargs
  try:
    payload = http_get(str(url))
  except Exception as exc:
    # Callers only expect `requests` exceptions, whatever the page raised.
    raise RequestException(str(exc)) from exc
  return Response(str(url), payload.get("status", 500), payload.get("text", ""))


def post(url: object, **kwargs: object) -> Response:
  del kwargs
  raise RequestException(f"HTTP POST is not supported in Web Runner ({url})")


class _ExceptionsModule(ModuleType):
  """`requests.exceptions`, where every unknown name is `RequestException`."""

  # The attribute names are the package's public API.
  RequestException = RequestException
  HTTPError = HTTPError
  ConnectionError = RequestException
  Timeout = RequestException
  JSONDecodeError = ValueError

  def __getattr__(self, name: str) -> type[RequestException]:
    if name.startswith("__"):
      raise AttributeError(name)
    return RequestException


def install(http_get: Callable[[str], HttpReply]) -> None:
  """Installs the stand-in; `http_get` fetches a URL through the page."""
  exceptions = _ExceptionsModule("requests.exceptions")
  module_stubs.register_module(
    "requests",
    is_package=True,
    RequestException=RequestException,
    HTTPError=HTTPError,
    ConnectionError=RequestException,
    Timeout=RequestException,
    Response=Response,
    Session=module_stubs.UniversalDummy,
    codes=module_stubs.UniversalDummy(),
    exceptions=exceptions,
    get=functools.partial(_get, http_get),
    post=post,
  )
  sys.modules["requests.exceptions"] = exceptions

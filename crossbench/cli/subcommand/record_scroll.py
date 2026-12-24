# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import datetime as dt
import logging
from typing import TYPE_CHECKING, Callable, ClassVar, Final, override

from crossbench.benchmarks.web_power.touch_replay.recorder_server import (
  TouchRecorderHttpServer,
)
from crossbench.cli.subcommand.base import CrossbenchSubcommand
from crossbench.parse import DurationParser, ObjectParser, PathParser
from crossbench.plt import PLATFORM
from crossbench.plt.ios import IOSPlatform

if TYPE_CHECKING:
  from crossbench import path as pth
  from crossbench.benchmarks.web_power.touch_replay.recording import (
    TouchRecording,
  )
  from crossbench.cli.parser import CBArgumentParser, CBNamespace
  from crossbench.cli.types import Subparsers
  from crossbench.plt.base import Platform

DEFAULT_RECORD_DURATION: Final[dt.timedelta] = dt.timedelta(seconds=20)
SAFARI_BUNDLE_ID: Final[str] = "com.apple.mobilesafari"

type RecorderServerFactory = Callable[
  [str, dt.timedelta], TouchRecorderHttpServer
]
type IOSPlatformFactory = Callable[[Platform, str | None], IOSPlatform]


class TouchScrollRecorder:
  """Records a single human touch scroll session from an iOS device."""

  PAGE_READY_TIMEOUT: ClassVar[dt.timedelta] = dt.timedelta(seconds=60)
  RECORDING_GRACE: ClassVar[dt.timedelta] = dt.timedelta(seconds=30)

  def __init__(
    self,
    output_path: pth.LocalPath,
    duration: dt.timedelta = DEFAULT_RECORD_DURATION,
    device_id: str | None = None,
    host: str | None = None,
    host_platform: Platform = PLATFORM,
    server_factory: RecorderServerFactory = TouchRecorderHttpServer,
    ios_platform_factory: IOSPlatformFactory = IOSPlatform,
  ) -> None:
    self._output_path: Final[pth.LocalPath] = output_path
    self._duration: Final[dt.timedelta] = DurationParser.positive_duration(
      duration, "duration"
    )
    self._device_id: Final[str | None] = device_id
    self._host: Final[str | None] = host
    self._host_platform: Final[Platform] = host_platform
    self._server_factory: Final[RecorderServerFactory] = server_factory
    self._ios_platform_factory: Final[IOSPlatformFactory] = ios_platform_factory

  def _resolve_server_host(self, ios_platform: IOSPlatform) -> str:
    if self._host is not None:
      return self._host
    if ios_platform.is_simulator:
      return "127.0.0.1"
    return self._host_platform.primary_interface_ip()

  def record(self) -> TouchRecording:
    if not self._host_platform.is_macos:
      raise RuntimeError("record-scroll requires a macOS host with Xcode.")
    ios_platform = self._ios_platform_factory(
      self._host_platform, self._device_id
    )
    server_host = self._resolve_server_host(ios_platform)
    with self._server_factory(server_host, self._duration) as server:
      logging.info("Opening touch recorder page: %s", server.url)
      ios_platform.launch_app(SAFARI_BUNDLE_ID, url=server.url)
      try:
        server.wait_until_page_ready(self.PAGE_READY_TIMEOUT)
      except TimeoutError as e:
        raise TimeoutError(
          f"Timed out waiting for {server.url} to load on the device. "
          "Verify that:\n"
          "  1. The device and host are on the same Wi-Fi network.\n"
          "  2. The Wi-Fi network does not isolate clients (such as guest or "
          "corporate networks).\n"
          f"  3. {server_host} is reachable from the device (if the host has "
          "multiple interfaces such as Ethernet and Wi-Fi, pass "
          "--host=<LAN_IP>)."
        ) from e
      server.start_recording()
      logging.info(
        "Recording human touch scrolls for %.1fs — scroll naturally on the "
        "device now.",
        self._duration.total_seconds(),
      )
      recording = server.wait_for_recording(
        self._duration + self.RECORDING_GRACE
      )
    recording.save(self._output_path)
    logging.info(
      "Saved %d touch gestures to %s",
      len(recording.gestures),
      self._output_path,
    )
    return recording


class RecordScrollSubcommand(CrossbenchSubcommand):
  NAME: ClassVar[str] = "record-scroll"

  @classmethod
  def _parse_output_path(cls, value: object) -> pth.LocalPath:
    path = PathParser.path(value, "--output")
    if path.is_dir():
      raise argparse.ArgumentTypeError(
        f"--output must be a file path, got directory: {path}"
      )
    return path

  @override
  def register_subcommand(
    self, subparsers: Subparsers
  ) -> argparse.ArgumentParser:
    self._parser = subparsers.add_parser(
      self.NAME,
      aliases=("record_scroll",),
      help=(
        "Records a human touch scroll gesture sequence on an iOS device "
        "to a JSON file for web-power --replay-scroll."
      ),
    )
    self._parser.set_defaults(crossbench_subcommand=self)
    return self.parser

  @override
  def add_cli_arguments(self, parser: CBArgumentParser) -> CBArgumentParser:
    parser.add_argument(
      "-o",
      "--output",
      type=self._parse_output_path,
      required=True,
      help="Destination JSON file path for the recorded TouchRecording.",
    )
    parser.add_argument(
      "--duration",
      type=DurationParser.positive_duration,
      default=DEFAULT_RECORD_DURATION,
      help=(
        "Active capture duration "
        f"(Default: {DEFAULT_RECORD_DURATION.total_seconds():.0f}s)."
      ),
    )
    parser.add_argument(
      "--device",
      type=ObjectParser.non_empty_str,
      default=None,
      help=(
        "iOS device UDID or name (auto-selects when one device is connected)."
      ),
    )
    parser.add_argument(
      "--host",
      type=ObjectParser.non_empty_str,
      default=None,
      help=(
        "Host IP address advertised to the device (defaults to "
        "primary_interface_ip() on physical devices or 127.0.0.1 on "
        "simulators)."
      ),
    )
    self.cli.add_debugging_arguments(parser)
    return parser

  @override
  def run(self, args: CBNamespace) -> None:
    recorder = TouchScrollRecorder(
      output_path=args.output,
      duration=args.duration,
      device_id=args.device,
      host=args.host,
    )
    recorder.record()

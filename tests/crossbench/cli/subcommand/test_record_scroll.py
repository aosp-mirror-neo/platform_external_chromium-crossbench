# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import datetime as dt
import tempfile
import unittest
from typing import Self
from unittest import mock

from crossbench import path as pth
from crossbench.benchmarks.web_power.touch_replay.recording import (
  TouchGesture,
  TouchPoint,
  TouchRecording,
  TouchViewport,
)
from crossbench.cli.cli import CrossBenchCLI
from crossbench.cli.subcommand.record_scroll import (
  SAFARI_BUNDLE_ID,
  RecordScrollSubcommand,
  TouchScrollRecorder,
)
from tests import test_helper
from tests.crossbench.base import BaseCliTestCase, SysExitTestException
from tests.crossbench.mock_helper import LinuxMockPlatform, MacOsMockPlatform


class _FakeIOSPlatform:
  def __init__(self, is_simulator: bool = False) -> None:
    self.is_simulator: bool = is_simulator
    self.launched: list[tuple[str, str | None]] = []

  def launch_app(
    self,
    component: str,
    *,
    url: str | None = None,
  ) -> None:
    self.launched.append((component, url))


class _FakeRecorderServer:
  def __init__(
    self,
    host: str,
    duration: dt.timedelta,
    recording: TouchRecording,
    timeout_on_ready: bool = False,
  ) -> None:
    self.host: str = host
    self.duration: dt.timedelta = duration
    self.url: str = f"http://{host}:8765/recorder.html"
    self._recording: TouchRecording = recording
    self._timeout_on_ready: bool = timeout_on_ready
    self.started: bool = False
    self.closed: bool = False

  def __enter__(self) -> Self:
    return self

  def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
    del exc_type, exc, tb
    self.closed = True

  def wait_until_page_ready(self, timeout: dt.timedelta) -> None:
    del timeout
    if self._timeout_on_ready:
      raise TimeoutError("page did not connect")

  def start_recording(self) -> None:
    self.started = True

  def wait_for_recording(self, timeout: dt.timedelta) -> TouchRecording:
    del timeout
    return self._recording


class RecordScrollSubcommandTestCase(BaseCliTestCase):
  def test_subcommand_registered_and_parses_args(self) -> None:
    subcommand = CrossBenchCLI().subcommands["record-scroll"]
    self.assertIsInstance(subcommand, RecordScrollSubcommand)
    with mock.patch(
      "crossbench.cli.subcommand.record_scroll.TouchScrollRecorder"
    ) as recorder_cls:
      self.run_cli(
        "record-scroll",
        "--output=/tmp/scroll.json",
        "--duration=15s",
        "--device=00001111-2222",
        "--host=192.168.1.50",
      )

    recorder_cls.assert_called_once_with(
      output_path=pth.LocalPath("/tmp/scroll.json"),
      duration=dt.timedelta(seconds=15),
      device_id="00001111-2222",
      host="192.168.1.50",
    )
    recorder_cls.return_value.record.assert_called_once_with()

  def test_rejects_directory_as_output(self) -> None:
    self.fs.create_dir("/tmp/existing_dir")
    with self.assertRaises(SysExitTestException):
      self.run_cli("record-scroll", "--output=/tmp/existing_dir")


class TouchScrollRecorderTestCase(unittest.TestCase):
  def _sample_recording(self) -> TouchRecording:
    return TouchRecording(
      duration=dt.timedelta(seconds=10),
      viewport=TouchViewport(width=440, height=796),
      gestures=(
        TouchGesture(
          start_offset=dt.timedelta(milliseconds=200),
          end_offset=dt.timedelta(milliseconds=450),
          points=(TouchPoint(0, 200, 600), TouchPoint(250, 200, 300)),
        ),
      ),
    )

  def test_records_and_saves_on_physical_ios_device(self) -> None:
    sample = self._sample_recording()
    fake_ios = _FakeIOSPlatform(is_simulator=False)
    servers: list[_FakeRecorderServer] = []

    def make_server(host: str, duration: dt.timedelta) -> _FakeRecorderServer:
      server = _FakeRecorderServer(host, duration, sample)
      servers.append(server)
      return server

    with tempfile.TemporaryDirectory() as tmp_dir:
      out_path = pth.LocalPath(tmp_dir) / "scroll.json"
      recorder = TouchScrollRecorder(
        output_path=out_path,
        duration=dt.timedelta(seconds=10),
        host_platform=MacOsMockPlatform(),
        # pyrefly: ignore[bad-argument-type]
        server_factory=make_server,
        # pyrefly: ignore[bad-argument-type]
        ios_platform_factory=lambda _host, _dev: fake_ios,
      )

      result = recorder.record()

      self.assertEqual(result, sample)
      self.assertEqual(TouchRecording.parse(out_path), sample)
      self.assertEqual(len(servers), 1)
      self.assertEqual(servers[0].host, "192.0.2.1")
      self.assertTrue(servers[0].started)
      self.assertTrue(servers[0].closed)
      self.assertEqual(fake_ios.launched, [(SAFARI_BUNDLE_ID, servers[0].url)])

  def test_simulator_uses_loopback_and_host_override_wins(self) -> None:
    sample = self._sample_recording()
    hosts_used: list[str] = []

    def make_server(host: str, duration: dt.timedelta) -> _FakeRecorderServer:
      hosts_used.append(host)
      return _FakeRecorderServer(host, duration, sample)

    with tempfile.TemporaryDirectory() as tmp_dir:
      sim_recorder = TouchScrollRecorder(
        output_path=pth.LocalPath(tmp_dir) / "sim.json",
        host_platform=MacOsMockPlatform(),
        # pyrefly: ignore[bad-argument-type]
        server_factory=make_server,
        # pyrefly: ignore[bad-argument-type]
        ios_platform_factory=lambda _h, _d: _FakeIOSPlatform(is_simulator=True),
      )
      sim_recorder.record()

      override_recorder = TouchScrollRecorder(
        output_path=pth.LocalPath(tmp_dir) / "override.json",
        host="10.0.0.5",
        host_platform=MacOsMockPlatform(),
        # pyrefly: ignore[bad-argument-type]
        server_factory=make_server,
        # pyrefly: ignore[bad-argument-type]
        ios_platform_factory=lambda _h, _d: _FakeIOSPlatform(is_simulator=True),
      )
      override_recorder.record()

    self.assertEqual(hosts_used, ["127.0.0.1", "10.0.0.5"])

  def test_page_ready_timeout_explains_network_causes(self) -> None:
    sample = self._sample_recording()
    recorder = TouchScrollRecorder(
      output_path=pth.LocalPath("/tmp/unused.json"),
      host_platform=MacOsMockPlatform(),
      # pyrefly: ignore[bad-argument-type]
      server_factory=lambda h, d: _FakeRecorderServer(
        h, d, sample, timeout_on_ready=True
      ),
      # pyrefly: ignore[bad-argument-type]
      ios_platform_factory=lambda _h, _d: _FakeIOSPlatform(is_simulator=False),
    )

    with self.assertRaisesRegex(TimeoutError, "same Wi-Fi") as ctx:
      recorder.record()

    self.assertIn("--host=<LAN_IP>", str(ctx.exception))

  def test_refuses_non_macos_host(self) -> None:
    recorder = TouchScrollRecorder(
      output_path=pth.LocalPath("/tmp/unused.json"),
      host_platform=LinuxMockPlatform(),
    )

    with self.assertRaisesRegex(RuntimeError, "macOS host"):
      recorder.record()


if __name__ == "__main__":
  test_helper.run_pytest(__file__)

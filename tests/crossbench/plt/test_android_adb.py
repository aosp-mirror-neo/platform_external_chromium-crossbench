# Copyright 2023 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import contextlib
import datetime as dt
import io
import os
import pathlib
import re
import struct
import unittest
import zipfile
from typing import TYPE_CHECKING, Any, Final, override
from unittest import mock

if TYPE_CHECKING:
  from collections.abc import Iterator

from pyfakefs.fake_filesystem import OSType

from crossbench import path as pth
from crossbench.action_runner.action.enums import ButtonClick
from crossbench.action_runner.action.position import UiSelectorConfig
from crossbench.action_runner.element_not_found_error import (
  ElementNotFoundError,
)
from crossbench.action_runner.input_events import (
  InputEvent,
  KeyEvent,
  MouseButtonEvent,
  MouseMoveEvent,
  TouchEvent,
  WaitEvent,
)
from crossbench.action_runner.keyboard_layout import W3C_TO_ANDROID_KEYCODE
from crossbench.action_runner.virtual_device.keyboard import (
  KeyboardVirtualDeviceConfig,
)
from crossbench.action_runner.virtual_device.mouse import (
  MouseVirtualDeviceConfig,
)
from crossbench.action_runner.virtual_device.touchscreen import (
  TouchscreenVirtualDeviceConfig,
)
from crossbench.action_runner.virtual_device.virtual_device_config import (
  VirtualDeviceConfig,
)
from crossbench.benchmarks.loading.point import Point
from crossbench.cli.config.secrets import GoogleUsernamePassword
from crossbench.device_config import RequiredDeviceConfig
from crossbench.helper.size import Size
from crossbench.helper.version import VersionParseError
from crossbench.helper.wait import WaitRange
from crossbench.plt.android_adb import (
  Adb,
  AndroidAdbPlatform,
  AndroidBuildType,
  AndroidDeviceInfo,
  AndroidVersion,
  adb_connect,
  adb_devices,
  is_adb_tcp_endpoint,
)
from crossbench.plt.arch import MachineArch
from crossbench.plt.axml import (
  RES_STRING_POOL_TYPE,
  RES_XML_START_ELEMENT_TYPE,
  RES_XML_TYPE,
  parse_binary_manifest_package_name,
)
from crossbench.plt.display_info import DisplayResolution
from crossbench.plt.evemu_platform_mixin import W3C_TO_LINUX, VirtualDeviceState
from crossbench.plt.port_manager import PortForwardException
from crossbench.plt.process_meminfo import ProcessMeminfo
from crossbench.plt.remote import RemotePopen
from crossbench.plt.thermal import ThermalStatus
from tests import test_helper
from tests.crossbench.mock_helper import ShResult, ShResultType, WinMockPlatform
from tests.crossbench.plt.helper import BasePosixMockPlatformTestCase
from third_party.protoc import (
  activitymanagerservice_pb2,
  windowmanagerservice_pb2,
)

ADB_DEVICE_SAMPLE_OUTPUT: Final = (
  "List of devices attached\n"
  "emulator-5556 device product:sdk_google_phone_x86_64 "
  "model:Android_SDK_built_for_x86_64 device:generic_x86_64\n"
)
ADB_DEVICES_SAMPLE_OUTPUT: Final = (
  f"{ADB_DEVICE_SAMPLE_OUTPUT}"
  "emulator-5554 device product:sdk_google_phone_x86 "
  "model:Android_SDK_built_for_x86 device:generic_x86\n"
  "0a388e93      device usb:1-1 product:razor model:Nexus_7 device:flo\n"
)

DUMPSYS_DISPLAY_OUTPUT: Final[str] = """
  SensorObserver
    mIsProxActive=false
    mDozeStateByDisplay:
      0 -> false
BrightnessSynchronizer
  mLatestIntBrightness=43
  mLatestFloatBrightness=0.163
  mCurrentUpdate=null
"""


def load_pb(path: str):
  return (pth.LocalPath(__file__).parent / "pb" / path).read_bytes()


DUMPSYS_MEMINFO_OUTPUT: Final = load_pb("dumpsys_meminfo.pb")
AC_POWERED_OUTPUT: Final = load_pb("battery/ac_powered.pb")
BATTERY_POWERED_OUTPUT: Final = load_pb("battery/battery_powered.pb")
DUMPSYS_WINDOW_DISPLAYS_OUTPUT: Final = load_pb("display/1080p.pb")

DUMPSYS_MEMINFO_TIMEOUT_OUTPUT: Final = b"""
*** SERVICE 'meminfo' DUMP TIMEOUT (1ms) EXPIRED ***
"""

DUMPSYS_MEMINFO_SYSTEM_OUTPUT: Final = b"""
          0K: GL mtrack
          0K: Other mtrack

Total RAM: 7,698,860K (status normal)
 Free RAM: 1,234K (2,345K cached pss + 3,456K cached kernel + 4,567K free)
DMA-BUF:   817,715K (      152K mapped +   817,563K unmapped)
DMA-BUF Heaps:    24,844K
DMA-BUF Heaps pool:         0K
      GPU:   258,796K (  258,796K dmabuf +         0K private)
      Kernel CMA:         0K
 Used RAM: 3,528,301K (1,772,358K used pss + 1,755,943K kernel)
 Lost RAM:   362,207K
     ZRAM:   557,480K physical used for 1,723,064K in swap (11,284K total swap)
   Tuning: 192 (large 512), oom 322,560K, restore limit 107,520K (high-end-gfx)
"""

DUMPSYS_MEMINFO_SYSTEM_OUTPUT_NO_DMA_BUF: Final = b"""
        800K: Ashmem
        324K: .ttf mmap
          0K: Cursor
          0K: Other mtrack

Total RAM: 3,486,196K (status moderate)
 Free RAM: 1,234K (2,345K cached pss + 3,456K cached kernel + 4,567K free)
      ION:   132,124K (  6,924K mapped +   125,200K unmapped +   0K pools)
      GPU:   194,788K
 Used RAM: 2,835,979K (2,170,795K used pss +   665,184K kernel)
 Lost RAM:   282,400K
     ZRAM:   203,732K physical used for 745,216K in swap (4,194,300K total swap)
   Tuning: 256 (large 512), oom 322,560K, restore limit 107,520K (high-end-gfx)
"""

DUMPSYS_MEMINFO_SYSTEM_PADDED_OUTPUT: Final = (
  b"          0K: EGL mtrack\n"
  b"          0K: GL mtrack\n"
  b"          0K: Other mtrack\n\n"
  b"Total RAM: 2,015,244K (status normal)\n"
  b" Free RAM:   884,501K (  431,185K cached pss +   253,440K cached kernel"
  b" +   199,876K free)\n"
  b"DMA-BUF:         0K (        0K mapped +         0K unmapped)\n"
  b"DMA-BUF Heaps:         0K\n"
  b"DMA-BUF Heaps pool:         0K\n"
  b" Used RAM: 1,250,985K (1,021,049K used pss +   229,936K kernel)\n"
  b" Lost RAM:   147,151K\n"
  b"     ZRAM:    90,796K physical used for   365,824K in swap"
  b" (1,511,428K total swap)\n"
  b"   Tuning: 192 (large 512), oom   322,560K, restore limit   107,520K"
  b" (high-end-gfx)\n"
)


class BaseAndroidAdbMockPlatformTestCase(BasePosixMockPlatformTestCase):
  DEVICE_ID = "emulator-5554"
  platform: AndroidAdbPlatform
  adb: Adb

  @override
  def setUp(self) -> None:
    self.adb_setup()
    super().setUp()

  @override
  def setup_platform(self):
    self.expect_startup_devices()
    self.adb = Adb(self.host_platform, self.DEVICE_ID)
    platform = AndroidAdbPlatform(
      self.host_platform, self.DEVICE_ID, adb=self.adb
    )
    self.mock_platform_str(platform, "adb.mock_platform.arm64")
    return platform

  def test_str(self):
    self.assertEqual(str(self.platform), "adb.mock_platform.arm64")

  def adb_setup(self):
    adb_patcher = mock.patch(
      "crossbench.plt.android_adb._find_adb_bin",
      return_value=pathlib.Path("adb"),
    )
    adb_patcher.start()
    self.addCleanup(adb_patcher.stop)

  def expect_startup_devices(self, devices: str = ADB_DEVICES_SAMPLE_OUTPUT):
    self.host_platform.expect_sh(pathlib.Path("adb"), "start-server")
    self.host_platform.expect_sh(
      pathlib.Path("adb"), "devices", "-l", result=devices
    )

  def expect_sh(self, *args, result: ShResultType = "", returncode: int = 0):
    self.expect_adb("shell", *args, result=result, returncode=returncode)

  def expect_path_check(
    self,
    flag: str,
    path: pth.AnyPathLike,
    exists: bool = True,
  ) -> None:
    self.expect_sh(
      f"'[' {flag} {self.platform.path(path)} ']'",
      returncode=0 if exists else 1,
    )

  def expect_adb(self, *args, result: ShResultType = "", returncode: int = 0):
    self.host_platform.expect_sh(
      pathlib.Path("adb"),
      "-s",
      self.DEVICE_ID,
      *args,
      result=result,
      returncode=returncode,
    )

  def test_is_android(self):
    self.assertTrue(self.platform.is_android)

  def test_trace_mark(self) -> None:
    self.expect_sh("tee /sys/kernel/tracing/trace_marker")
    self.platform.trace_mark("android-mark")

  @override
  def test_screenshot_bytes(self) -> None:
    expected = b"\x89PNG\r\n\x1a\n"
    self.expect_sh("screencap -p", result=expected)
    self.assertEqual(self.platform.screenshot_bytes(), expected)

  def test_clear_memory_page_cache(self):
    self.expect_sh("getprop ro.build.version.sdk", result="37")
    self.expect_sh("sync")
    self.expect_sh("setprop perf.drop_caches 3")
    self.expect_sh("getprop perf.drop_caches", result="3")
    self.expect_sh("getprop perf.drop_caches", result="0")
    with mock.patch.object(
      self.platform, "sh", wraps=self.platform.sh
    ) as mock_sh:
      self.platform.clear_memory_page_cache()
    mock_sh.assert_has_calls(
      [
        mock.call("sync"),
        mock.call("setprop", "perf.drop_caches", "3"),
      ]
    )

  def test_clear_memory_page_cache_unsupported_sdk(self):
    with mock.patch.object(
      self.adb,
      "getprop",
      return_value=str(AndroidAdbPlatform.MIN_DROP_CACHES_SDK_VERSION - 1),
    ):
      with self.assertLogs(level="ERROR") as cm:
        with mock.patch.object(self.platform, "sh") as mock_sh:
          self.platform.clear_memory_page_cache()
          mock_sh.assert_not_called()
          self.assertIn(
            "Cannot clear memory page cache on Android SDK", cm.output[0]
          )

  def test_clock_boottime_ns(self) -> None:
    self.expect_sh("cat /proc/uptime", result="521909.79 3504712.93\n")
    self.assertEqual(self.platform.clock_boottime_ns(), 521_909_790_000_000)

  def test_name(self):
    self.assertEqual(self.platform.name, "android")

  def test_os_name(self):
    self.assertEqual(self.platform.os_name, "android")

  def test_popen_kill_all_sends_remote_adb_kill(self):
    self.expect_sh(
      "mktemp /data/local/tmp/XXXXXXXXXXX", result="/data/local/tmp/pid1"
    )
    self.expect_sh("mv /data/local/tmp/pid1 /data/local/tmp/pid1popen_pid_")
    self.expect_sh("cat /data/local/tmp/pid1popen_pid_", result="4242\n")
    self.expect_sh("'[' -e /data/local/tmp/pid1popen_pid_ ']'")
    self.expect_sh("rm /data/local/tmp/pid1popen_pid_")
    self.expect_sh("kill -9 4242")
    with (
      mock.patch(
        "subprocess.Popen.__init__", return_value=None
      ) as mock_popen_init,
      mock.patch("subprocess.Popen.poll", return_value=None),
      mock.patch("subprocess.Popen.send_signal") as mock_local_send_signal,
    ):
      proc = self.platform.popen("sleep", "5")
      self.assertIsInstance(proc, RemotePopen)
      self.assertEqual(proc.remote_pid, 4242)
      mock_popen_init.assert_called_once_with(
        [
          self.adb._adb_bin,
          "-s",
          self.DEVICE_ID,
          "shell",
          "set -m; sleep 5 & PID=$!"
          " && echo $PID >/data/local/tmp/pid1popen_pid_ && wait $PID",
        ],
        bufsize=-1,
        stdout=None,
        stderr=None,
        stdin=None,
      )
      self.assertEqual(self.platform.active_popens, (proc,))
      self.assertEqual(self.host_platform.active_popens, ())

      self.platform.kill_all_popens()
      mock_local_send_signal.assert_not_called()
      self.assertEqual(
        self.host_platform.sh_cmds[-1],
        (self.adb._adb_bin, "-s", self.DEVICE_ID, "shell", "kill -9 4242"),
      )

  def test_is_battery_powered(self):
    self.expect_sh("dumpsys battery --proto", result=AC_POWERED_OUTPUT)
    self.assertFalse(self.platform.is_battery_powered)

    self.expect_sh("dumpsys battery --proto", result=BATTERY_POWERED_OUTPUT)
    self.assertTrue(self.platform.is_battery_powered)

  def test_display_details(self):
    self.expect_sh(
      "dumpsys window displays --proto", result=DUMPSYS_WINDOW_DISPLAYS_OUTPUT
    )
    result = self.platform.display_details()
    self.assertEqual(len(result), 1)
    self.assertDictEqual(
      result[0],
      {
        "resolution": DisplayResolution(1920, 1080),
        "refresh_rate": -1,
      },
    )

  def test_unique_name(self):
    platform_2 = AndroidAdbPlatform(
      self.host_platform, "SomeDeviceId", adb=self.adb
    )
    self.assertNotEqual(self.platform.unique_name, platform_2.unique_name)

  def _create_activities_proto(self, *tasks: tuple[int, int, str]) -> bytes:
    dump = (
      activitymanagerservice_pb2.ActivityManagerServiceDumpActivitiesProto()
    )
    wc = dump.root_window_container.window_container
    for task_id, activity_type, real_activity in tasks:
      task = wc.children.add().task
      task.id = task_id
      task.activity_type = activity_type
      task.real_activity = real_activity
    return dump.SerializeToString()

  @override
  def test_get_active_tasks(self) -> None:
    proto_out = self._create_activities_proto(
      (1000154, 1, "com.google.android.calculator/.Calculator"),
      (1000151, 1, "com.dropbox.android/.activity.DropboxBrowser"),
      (1000001, 2, "com.google.android.apps.nexuslauncher/.Launcher"),
    )
    self.expect_sh("dumpsys activity --proto activities", result=proto_out)
    self.assertEqual(
      self.platform.get_active_tasks(),
      ["com.google.android.calculator", "com.dropbox.android"],
    )

  @override
  def test_setup(self) -> None:
    self.expect_sh("am get-current-user", result="0\n")
    self.expect_sh("getprop ro.build.version.sdk", result="35")
    self.expect_sh("cmd user is-headless-system-user-mode", result="false\n")
    self.expect_sh("settings get global device_provisioned", result="1\n")
    self.platform.setup()

  @override
  def test_is_desktop(self) -> None:
    self.expect_sh(
      "getprop ro.build.characteristics", result="desktop,nosdcard"
    )
    self.assertTrue(self.platform.is_desktop)

  def _create_displays_proto(
    self, *displays: tuple[int, int, int, int]
  ) -> bytes:
    """Builds a WindowManagerServiceDumpProto from (id, w, h, rotation)."""
    dump: windowmanagerservice_pb2.WindowManagerServiceDumpProto = (
      windowmanagerservice_pb2.WindowManagerServiceDumpProto()
    )
    wc: windowmanagerservice_pb2.WindowContainerProto = (
      dump.root_window_container.window_container
    )
    for display_id, width, height, rotation in displays:
      dc: windowmanagerservice_pb2.DisplayContentProto = (
        wc.children.add().display_content
      )
      dc.id = display_id
      dc.display_info.logical_width = width
      dc.display_info.logical_height = height
      dc.display_rotation.rotation = rotation
    return dump.SerializeToString()

  def _locked_rotation_config(
    self, user_rotation: list[int | str]
  ) -> RequiredDeviceConfig:
    """Returns the device config that locks rotation to user_rotation."""
    return RequiredDeviceConfig.parse(
      {
        "android": {
          "settings": {
            "system": {
              "accelerometer_rotation": [0, "null"],
              "user_rotation": user_rotation,
            }
          }
        }
      }
    )

  @override
  def test_landscape_device_config(self) -> None:
    self.expect_sh(
      "dumpsys window displays --proto",
      result=self._create_displays_proto((0, 1080, 2404, 0)),
    )
    self.assertEqual(
      self.platform.landscape_device_config(),
      self._locked_rotation_config([1, 3]),
    )


class AndroidAdbOnWinMockPlatformTestCase(BaseAndroidAdbMockPlatformTestCase):
  __test__ = True

  @override
  def setUp(self) -> None:
    super().setUp()
    self.fs.os = OSType.WINDOWS

  @override
  def setup_host_platform(self):
    return WinMockPlatform()

  def test_host_platform(self):
    self.assertTrue(self.platform.host_platform.is_win)
    self.assertIsInstance(
      self.platform.host_path("foo/bar"), pathlib.PureWindowsPath
    )
    self.assertNotEqual(
      str(self.platform.host_path("foo/bar")),
      str(self.platform.path("foo/bar")),
    )

  def test_mktemp(self):
    self.assertTrue(self.platform.default_tmp_dir.is_absolute())
    self.assertIsInstance(self.platform.default_tmp_dir, pathlib.PurePosixPath)
    self.expect_sh("mktemp -d /data/local/tmp/custom_prefix.XXXXXXXXXXX")
    self.platform.mkdtemp(prefix="custom_prefix.")

  def test_mktemp_prefix_and_suffix(self):
    # suffix need special handling on android.
    self.assertTrue(self.platform.default_tmp_dir.is_absolute())
    self.assertIsInstance(self.platform.default_tmp_dir, pathlib.PurePosixPath)
    self.expect_sh(
      "mktemp -d /data/local/tmp/custom_prefix.XXXXXXXXXXX",
      result="/data/local/tmp/custom_prefix.RANDOM",
    )
    self.expect_sh(
      "mv /data/local/tmp/custom_prefix.RANDOM "
      "/data/local/tmp/custom_prefix.RANDOM.custom_suffix"
    )
    self.platform.mkdtemp(".custom_suffix", "custom_prefix.")

  def test_mktemp_suffix(self):
    # suffix need special handling on android.
    self.assertTrue(self.platform.default_tmp_dir.is_absolute())
    self.assertIsInstance(self.platform.default_tmp_dir, pathlib.PurePosixPath)
    self.expect_sh(
      "mktemp -d /data/local/tmp/XXXXXXXXXXX", result="/data/local/tmp/RANDOM"
    )
    self.expect_sh(
      "mv /data/local/tmp/RANDOM /data/local/tmp/RANDOM.custom_suffix"
    )
    self.platform.mkdtemp(".custom_suffix")

  def test_push(self):
    local_path = self.host_platform.path("C:/foo/push.local.data")
    remote_path = self.platform.default_tmp_dir / "push.remote.data"
    self.assertIsInstance(local_path, pathlib.PureWindowsPath)
    self.fs.create_file(local_path, contents="some data")
    self.expect_adb(
      "push", "C:\\foo\\push.local.data", "/data/local/tmp/push.remote.data"
    )
    # Testing Windows PurePath handling on a mocked host platform.
    # pyrefly: ignore[bad-argument-type]
    self.platform.push(local_path, remote_path)

  def test_push_remote_win_path(self):
    local_path = self.host_platform.path("C:/foo/push.local.data")
    remote_path = self.platform.path("custom/push.remote.data")
    self.assertIsInstance(local_path, pathlib.PureWindowsPath)
    self.fs.create_file(local_path, contents="some data")
    self.expect_adb(
      "push", "C:\\foo\\push.local.data", "custom/push.remote.data"
    )
    # Testing Windows PurePath handling on a mocked host platform.
    # pyrefly: ignore[bad-argument-type]
    self.platform.push(local_path, remote_path)


class AndroidAdbMockPlatformTest(BaseAndroidAdbMockPlatformTestCase):
  __test__ = True

  def test_create_no_devices(self):
    self.expect_startup_devices("List of devices attached")
    with self.assertRaises(ValueError):
      Adb(self.host_platform, self.DEVICE_ID)

  def test_create_default_too_many_devices(self):
    self.expect_startup_devices()
    with self.assertRaisesRegex(ValueError, r"(?i)too many"):
      Adb(self.host_platform)

  def test_create_default_one_device(self):
    self.expect_startup_devices(ADB_DEVICE_SAMPLE_OUTPUT)
    adb = Adb(self.host_platform)
    self.assertEqual(adb.serial_id, "emulator-5556")

  def test_create_default_one_device_invalid(self):
    self.expect_startup_devices(ADB_DEVICE_SAMPLE_OUTPUT)
    with self.assertRaisesRegex(ValueError, r"(?i)invalid device identifier"):
      Adb(self.host_platform, "")

  def test_create_by_name(self):
    self.expect_startup_devices(ADB_DEVICES_SAMPLE_OUTPUT)
    adb = Adb(self.host_platform, "Nexus_7")
    self.assertEqual(adb.serial_id, "0a388e93")
    self.expect_startup_devices(ADB_DEVICES_SAMPLE_OUTPUT)
    adb = Adb(self.host_platform, "Nexus 7")
    self.assertEqual(adb.serial_id, "0a388e93")

  def test_create_by_name_duplicate(self):
    self.expect_startup_devices(ADB_DEVICES_SAMPLE_OUTPUT)
    with self.assertRaisesRegex(ValueError, "devices"):
      Adb(self.host_platform, "Android_SDK_built_for_x86")

  def test_basic_properties(self):
    self.assertTrue(self.platform.is_remote)
    self.assertEqual(self.platform.name, "android")
    self.assertIs(self.platform.host_platform, self.host_platform)
    self.assertEqual(
      self.platform.default_tmp_dir, pathlib.PurePosixPath("/data/local/tmp/")
    )

  def test_adb_basic_properties(self):
    self.assertEqual(self.adb.serial_id, self.DEVICE_ID)
    self.assertEqual(
      self.adb.device_info,
      AndroidDeviceInfo(
        device_id=self.DEVICE_ID,
        name="generic_x86",
        model="Android_SDK_built_for_x86",
        product="sdk_google_phone_x86",
      ),
    )
    self.assertIn(self.DEVICE_ID, str(self.adb))

  @contextlib.contextmanager
  def patch_getprop(
    self,
    return_value: Any = AndroidAdbPlatform.MIN_UINPUT_SDK_VERSION - 1,
  ) -> Iterator[mock.MagicMock]:
    with mock.patch.object(
      self.adb, "getprop", return_value=str(return_value)
    ) as mock_getprop:
      yield mock_getprop

  def test_sdk_version(self) -> None:
    with self.patch_getprop(37):
      self.assertEqual(self.adb.sdk_version, 37)

  def test_build_type(self) -> None:
    with self.patch_getprop("userdebug") as mock_getprop:
      self.assertEqual(self.adb.build_type, "userdebug")
      mock_getprop.assert_called_once_with("ro.build.type")

  @contextlib.contextmanager
  def _patch_uinput_setup(
    self,
    sdk_version: int = AndroidAdbPlatform.MIN_UINPUT_SDK_VERSION,
  ) -> Iterator[tuple[mock.MagicMock, mock.MagicMock]]:
    mock_proc = mock.MagicMock()
    mock_proc.poll.return_value = None
    mock_proc.stdin = mock.MagicMock()
    with self.patch_getprop(sdk_version):
      with mock.patch.object(
        self.platform, "popen", return_value=mock_proc
      ) as mock_popen:
        yield mock_popen, mock_proc

  def test_setup_virtual_devices(self) -> None:
    with self._patch_uinput_setup() as (mock_popen, mock_proc):
      self.platform.setup_virtual_devices(
        (KeyboardVirtualDeviceConfig(name="kb1"),)
      )
      mock_popen.assert_called_once_with("uinput", "-", stdin=mock.ANY)
      self.assertIn("kb1", self.platform._virtual_devices)
      self.assertIs(self.platform._virtual_devices["kb1"].proc, mock_proc)
      mock_proc.stdin.write.assert_called_once()
      written_header = mock_proc.stdin.write.call_args[0][0].decode("utf-8")
      self.assertTrue(written_header.endswith("E: 0.000000 0000 0000 0000\n"))
      mock_proc.stdin.flush.assert_called_once()

  def test_setup_virtual_devices_unsupported_sdk(self) -> None:
    sdk_version = AndroidAdbPlatform.MIN_UINPUT_SDK_VERSION - 1
    with self._patch_uinput_setup(sdk_version=sdk_version) as (mock_popen, _):
      with self.assertLogs(level="WARNING") as cm:
        self.platform.setup_virtual_devices(
          (KeyboardVirtualDeviceConfig(name="kb1"),)
        )
        mock_popen.assert_not_called()
        self.assertNotIn("kb1", self.platform._virtual_devices)
        self.assertIn(
          "uinput injection is only supported on Android SDK", cm.output[0]
        )

  def test_setup_virtual_devices_touchscreen(self) -> None:
    with self._patch_uinput_setup() as (mock_popen, mock_proc):
      self.platform.setup_virtual_devices(
        (
          TouchscreenVirtualDeviceConfig(
            name="touch1", width=1080, height=2400
          ),
        )
      )
      mock_popen.assert_called_once_with("uinput", "-", stdin=mock.ANY)
      self.assertIn("touch1", self.platform._virtual_devices)
      self.assertIs(self.platform._virtual_devices["touch1"].proc, mock_proc)
      mock_proc.stdin.write.assert_called_once()
      written_header = mock_proc.stdin.write.call_args[0][0].decode("utf-8")
      self.assertIn("N: touch1", written_header)
      self.assertIn("A: 35 0 1080 0 0 12", written_header)
      self.assertIn("A: 36 0 2400 0 0 12", written_header)
      self.assertTrue(written_header.endswith("E: 0.000000 0000 0000 0000\n"))
      mock_proc.stdin.flush.assert_called_once()

  def test_setup_virtual_devices_touchscreen_fallback_resolution(self) -> None:
    with self._patch_uinput_setup() as (mock_popen, mock_proc):
      with mock.patch.object(
        self.platform,
        "display_resolution",
        return_value=DisplayResolution(1440, 3120),
      ) as mock_res:
        self.platform.setup_virtual_devices(
          (TouchscreenVirtualDeviceConfig(name="touch1"),)
        )
        mock_res.assert_called_once()
        mock_popen.assert_called_once_with("uinput", "-", stdin=mock.ANY)
        self.assertIn("touch1", self.platform._virtual_devices)
        written_header = mock_proc.stdin.write.call_args[0][0].decode("utf-8")
        self.assertIn("N: touch1", written_header)
        self.assertIn("A: 35 0 1440 0 0 12", written_header)
        self.assertIn("A: 36 0 3120 0 0 12", written_header)

  def test_setup_virtual_devices_mouse(self) -> None:
    with self._patch_uinput_setup() as (mock_popen, mock_proc):
      self.platform.setup_virtual_devices(
        (MouseVirtualDeviceConfig(name="mouse1", width=1920, height=1080),)
      )
      mock_popen.assert_called_once_with("uinput", "-", stdin=mock.ANY)
      self.assertIn("mouse1", self.platform._virtual_devices)
      self.assertIs(self.platform._virtual_devices["mouse1"].proc, mock_proc)
      mock_proc.stdin.write.assert_called_once()
      written_header = mock_proc.stdin.write.call_args[0][0].decode("utf-8")
      self.assertIn("N: mouse1", written_header)
      self.assertIn("A: 35 0 1920 0 0 0", written_header)
      self.assertIn("A: 36 0 1080 0 0 0", written_header)
      self.assertTrue(written_header.endswith("E: 0.000000 0000 0000 0000\n"))
      mock_proc.stdin.flush.assert_called_once()

  def test_setup_virtual_devices_mouse_fallback_resolution(self) -> None:
    with self._patch_uinput_setup() as (mock_popen, mock_proc):
      with mock.patch.object(
        self.platform,
        "display_resolution",
        return_value=DisplayResolution(1440, 3120),
      ) as mock_res:
        self.platform.setup_virtual_devices(
          (MouseVirtualDeviceConfig(name="mouse1"),)
        )
        mock_res.assert_called_once()
        mock_popen.assert_called_once_with("uinput", "-", stdin=mock.ANY)
        self.assertIn("mouse1", self.platform._virtual_devices)
        written_header = mock_proc.stdin.write.call_args[0][0].decode("utf-8")
        self.assertIn("N: mouse1", written_header)
        self.assertIn("A: 35 0 1440 0 0 0", written_header)
        self.assertIn("A: 36 0 3120 0 0 0", written_header)

  def test_setup_virtual_devices_unsupported(self) -> None:
    unsupported_config = mock.MagicMock(spec=VirtualDeviceConfig)
    unsupported_config.device_type = "unsupported_device_type"
    unsupported_config.name = "touch1"

    with self.patch_getprop(AndroidAdbPlatform.MIN_UINPUT_SDK_VERSION):
      with self.assertRaisesRegex(
        ValueError, "Unsupported virtual device type"
      ):
        self.platform.setup_virtual_devices((unsupported_config,))

  def test_execute_evemu_script(self) -> None:
    mock_proc = mock.MagicMock()
    mock_proc.poll.return_value = None
    mock_proc.stdin = mock.MagicMock()
    self.platform._virtual_devices["kb1"] = VirtualDeviceState(mock_proc)

    with self.patch_getprop(AndroidAdbPlatform.MIN_UINPUT_SDK_VERSION):
      self.platform._execute_evemu_script("kb1", "E: 0.000000 0001 001e 0001\n")
      mock_proc.stdin.write.assert_called_once_with(
        b"E: 0.000000 0001 001e 0001\n"
      )
      mock_proc.stdin.flush.assert_called_once()

  def test_inject_input_events_uinput_android_keycodes(self) -> None:
    self.assertTrue(
      set(W3C_TO_LINUX.values()).isdisjoint(
        AndroidAdbPlatform.ANDROID_KEYCODE_TO_LINUX.values()
      )
    )
    mock_proc = mock.MagicMock()
    mock_proc.poll.return_value = None
    mock_proc.stdin = mock.MagicMock()
    self.platform._virtual_devices["kb1"] = VirtualDeviceState(mock_proc)
    self.platform._virtual_device_configs["kb1"] = KeyboardVirtualDeviceConfig(
      name="kb1"
    )

    with (
      self.patch_getprop(AndroidAdbPlatform.MIN_UINPUT_SDK_VERSION),
      mock.patch.object(self.platform, "sleep"),
    ):
      self.platform.inject_input_events(
        "kb1",
        (
          KeyEvent("KEYCODE_APP_SWITCH", is_down=True),
          KeyEvent("KEYCODE_APP_SWITCH", is_down=False),
        ),
      )
      mock_proc.stdin.write.assert_called_once_with(
        b"E: 1.000000 0001 0244 0001\n"
        b"E: 1.000000 0000 0000 0000\n"
        b"E: 1.000000 0001 0244 0000\n"
        b"E: 1.000000 0000 0000 0000\n"
        b"E: 1.000000 0000 0000 0000\n"
      )

  def test_execute_evemu_script_uninitialized(self) -> None:
    with self.patch_getprop(AndroidAdbPlatform.MIN_UINPUT_SDK_VERSION):
      with self.assertRaisesRegex(
        RuntimeError, "Virtual device 'unknown' was not initialized"
      ):
        self.platform._execute_evemu_script("unknown", "E: ...")

  def test_execute_evemu_script_unsupported_sdk(self) -> None:
    with self.patch_getprop():
      with self.assertRaisesRegex(
        NotImplementedError,
        f"Virtual device uinput injection is only supported on Android SDK "
        f"{AndroidAdbPlatform.MIN_UINPUT_SDK_VERSION}+",
      ):
        self.platform._execute_evemu_script("kb1", "E: ...")

  def test_inject_input_events_legacy_sdk_touch_tap(self) -> None:
    self.expect_sh("input tap 100 200")
    events = (
      TouchEvent(Point(100, 200), is_down=True),
      WaitEvent(dt.timedelta(milliseconds=50)),
      TouchEvent(Point(100, 200), is_down=False),
    )
    with self.patch_getprop():
      self.platform.inject_input_events("default_touchscreen", events)

  def test_inject_input_events_legacy_sdk_touch_long_press_raises(self) -> None:
    events = (
      TouchEvent(Point(100, 200), is_down=True),
      WaitEvent(dt.timedelta(milliseconds=500)),
      TouchEvent(Point(100, 200), is_down=False),
    )
    with self.patch_getprop():
      with self.assertRaisesRegex(
        NotImplementedError,
        "Non-zero click duration \\(long-press\\) is not supported",
      ):
        self.platform.inject_input_events("default_touchscreen", events)

  def test_inject_input_events_legacy_sdk_touch_swipe(self) -> None:
    self.expect_sh("input swipe 100 200 300 400 500")
    events = (
      TouchEvent(Point(100, 200), is_down=True),
      WaitEvent(dt.timedelta(milliseconds=250)),
      TouchEvent(Point(200, 300), is_down=True),
      WaitEvent(dt.timedelta(milliseconds=250)),
      TouchEvent(Point(300, 400), is_down=True),
      TouchEvent(Point(300, 400), is_down=False),
    )
    with self.patch_getprop():
      self.platform.inject_input_events("default_touchscreen", events)

  def test_inject_input_events_legacy_sdk_touch_multi_gesture_swipes(
    self,
  ) -> None:
    self.expect_sh("input swipe 540 2000 540 800 900")
    self.expect_sh("input swipe 540 800 540 2000 900")
    events = (
      TouchEvent(Point(540, 2000), is_down=True),
      WaitEvent(dt.timedelta(milliseconds=750)),
      TouchEvent(Point(540, 800), is_down=True),
      WaitEvent(dt.timedelta(milliseconds=150)),
      TouchEvent(Point(540, 800), is_down=False),
      WaitEvent(dt.timedelta(milliseconds=100)),
      TouchEvent(Point(540, 800), is_down=True),
      WaitEvent(dt.timedelta(milliseconds=750)),
      TouchEvent(Point(540, 2000), is_down=True),
      WaitEvent(dt.timedelta(milliseconds=150)),
      TouchEvent(Point(540, 2000), is_down=False),
    )
    with (
      self.patch_getprop(),
      mock.patch.object(self.platform, "sleep") as mock_sleep,
    ):
      self.platform.inject_input_events("default_touchscreen", events)
    mock_sleep.assert_called_once_with(dt.timedelta(milliseconds=100))

  def test_inject_input_events_legacy_sdk_mouse_raises(self) -> None:
    with self.patch_getprop():
      with self.assertRaisesRegex(
        NotImplementedError, "Mouse input injection is not supported"
      ):
        self.platform.inject_input_events(
          "default_mouse", (MouseMoveEvent(Point(10, 20)),)
        )
      with self.assertRaisesRegex(
        NotImplementedError, "Mouse input injection is not supported"
      ):
        self.platform.inject_input_events(
          "default_mouse", (MouseButtonEvent(ButtonClick.LEFT, is_down=True),)
        )

  def test_inject_input_events_legacy_sdk_keyboard_text(self) -> None:
    self.expect_sh("input keyboard text Hi%s1")
    events = (
      KeyEvent("ShiftLeft", is_down=True),
      KeyEvent("KeyH", is_down=True),
      KeyEvent("KeyH", is_down=False),
      KeyEvent("ShiftLeft", is_down=False),
      KeyEvent("KeyI", is_down=True),
      KeyEvent("KeyI", is_down=False),
      KeyEvent("Space", is_down=True),
      KeyEvent("Space", is_down=False),
      KeyEvent("Digit1", is_down=True),
      KeyEvent("Digit1", is_down=False),
    )
    with self.patch_getprop():
      self.platform.inject_input_events("default_keyboard", events)

  def test_inject_input_events_legacy_sdk_keyboard_text_flushes_on_keyevent(
    self,
  ) -> None:
    self.expect_sh("input keyboard text hi")
    self.expect_sh("input keyevent KEYCODE_ENTER")
    self.expect_sh("input keyboard text ok")
    events = (
      KeyEvent("KeyH", is_down=True),
      KeyEvent("KeyH", is_down=False),
      KeyEvent("KeyI", is_down=True),
      KeyEvent("KeyI", is_down=False),
      KeyEvent("Enter", is_down=True),
      KeyEvent("Enter", is_down=False),
      KeyEvent("KeyO", is_down=True),
      KeyEvent("KeyO", is_down=False),
      KeyEvent("KeyK", is_down=True),
      KeyEvent("KeyK", is_down=False),
    )
    with self.patch_getprop():
      self.platform.inject_input_events("default_keyboard", events)

  def test_inject_input_events_legacy_sdk_keyboard_text_timed(self) -> None:
    self.expect_sh("input keyboard text a")
    self.expect_sh("input keyboard text %s")
    events = (
      KeyEvent("KeyA", is_down=True),
      WaitEvent(dt.timedelta(milliseconds=200)),
      KeyEvent("KeyA", is_down=False),
      WaitEvent(dt.timedelta(milliseconds=300)),
      KeyEvent("Space", is_down=True),
      WaitEvent(dt.timedelta(milliseconds=200)),
      KeyEvent("Space", is_down=False),
      WaitEvent(dt.timedelta(milliseconds=300)),
    )
    with self.patch_getprop():
      with mock.patch.object(self.platform, "sleep") as mock_sleep:
        self.platform.inject_input_events("default_keyboard", events)
        self.assertEqual(mock_sleep.call_count, 2)

  def test_inject_input_events_legacy_sdk_keyevent(self) -> None:
    self.expect_sh("input keyevent KEYCODE_ENTER")
    self.expect_sh("input keyevent KEYCODE_BACK")
    self.expect_sh("input keyevent KEYCODE_F11")
    events = (
      KeyEvent("Enter", is_down=True),
      KeyEvent("Enter", is_down=False),
      KeyEvent("KEYCODE_BACK", is_down=True),
      KeyEvent("KEYCODE_BACK", is_down=False),
      KeyEvent("F11", is_down=True),
      KeyEvent("F11", is_down=False),
    )
    with self.patch_getprop():
      self.platform.inject_input_events("default_keyboard", events)

  def test_inject_input_events_legacy_sdk_keyboard_chords(self) -> None:
    self.expect_sh("input keycombination KEYCODE_CTRL_LEFT KEYCODE_L")
    self.expect_sh("input keyboard text hi")
    self.expect_sh(
      "input keycombination KEYCODE_CTRL_LEFT KEYCODE_SHIFT_RIGHT KEYCODE_N"
    )
    self.expect_sh("input keycombination KEYCODE_CTRL_LEFT KEYCODE_EQUALS")
    self.expect_sh("input keycombination KEYCODE_CTRL_LEFT KEYCODE_MINUS")
    self.expect_sh("input keyboard text a")
    self.expect_sh("input keyevent KEYCODE_META_LEFT")
    self.expect_sh("input keycombination KEYCODE_SHIFT_LEFT KEYCODE_TAB")
    self.expect_sh("input keyboard text B")
    events = (
      KeyEvent("ControlLeft", is_down=True),
      KeyEvent("KeyL", is_down=True),
      KeyEvent("KeyL", is_down=False),
      KeyEvent("ControlLeft", is_down=False),
      KeyEvent("KeyH", is_down=True),
      KeyEvent("KeyH", is_down=False),
      KeyEvent("KeyI", is_down=True),
      KeyEvent("KeyI", is_down=False),
      KeyEvent("ControlLeft", is_down=True),
      KeyEvent("ShiftRight", is_down=True),
      KeyEvent("KeyN", is_down=True),
      KeyEvent("KeyN", is_down=False),
      KeyEvent("ShiftRight", is_down=False),
      KeyEvent("ControlLeft", is_down=False),
      KeyEvent("ControlLeft", is_down=True),
      KeyEvent("Equal", is_down=True),
      KeyEvent("Equal", is_down=False),
      WaitEvent(dt.timedelta(milliseconds=500)),
      KeyEvent("Minus", is_down=True),
      KeyEvent("Minus", is_down=False),
      KeyEvent("ControlLeft", is_down=False),
      KeyEvent("KeyA", is_down=True),
      KeyEvent("KeyA", is_down=False),
      KeyEvent("MetaLeft", is_down=True),
      WaitEvent(dt.timedelta(milliseconds=50)),
      KeyEvent("MetaLeft", is_down=False),
      KeyEvent("ShiftLeft", is_down=True),
      KeyEvent("Tab", is_down=True),
      KeyEvent("Tab", is_down=False),
      KeyEvent("ShiftLeft", is_down=False),
      KeyEvent("ShiftLeft", is_down=True),
      KeyEvent("ShiftRight", is_down=True),
      KeyEvent("ShiftLeft", is_down=False),
      KeyEvent("KeyB", is_down=True),
      KeyEvent("KeyB", is_down=False),
      KeyEvent("ShiftRight", is_down=False),
    )
    with (
      self.patch_getprop(),
      mock.patch.object(self.platform, "sleep") as mock_sleep,
    ):
      self.platform.inject_input_events("default_keyboard", events)
    self.assertEqual(
      mock_sleep.call_args_list,
      [
        mock.call(dt.timedelta(milliseconds=500)),
        mock.call(dt.timedelta(milliseconds=50)),
      ],
    )

  def test_inject_input_events_legacy_sdk_keycombination_unsupported(
    self,
  ) -> None:
    events = (
      KeyEvent("ControlLeft", is_down=True),
      KeyEvent("KeyL", is_down=True),
      KeyEvent("KeyL", is_down=False),
      KeyEvent("ControlLeft", is_down=False),
    )
    with self.patch_getprop(32):
      with self.assertRaisesRegex(NotImplementedError, "SDK 33"):
        self.platform.inject_input_events("default_keyboard", events)

  def test_w3c_to_android_keycode_covers_all_linux_keys(self) -> None:
    for w3c_code in W3C_TO_LINUX:
      self.assertIn(w3c_code, W3C_TO_ANDROID_KEYCODE)
      mapped = W3C_TO_ANDROID_KEYCODE[w3c_code]
      self.assertTrue(
        mapped.startswith("KEYCODE_"),
        f"Expected KEYCODE_* for {w3c_code!r}, got {mapped!r}",
      )

  def test_inject_input_events_legacy_sdk_unsupported_event(self) -> None:
    with self.patch_getprop():
      with self.assertRaisesRegex(ValueError, "Unsupported InputEvent type"):
        self.platform.inject_input_events("default_keyboard", (InputEvent(),))

  def test_inject_input_events_legacy_sdk_interleaved_raises(self) -> None:
    events = (
      KeyEvent("KeyA", is_down=True),
      TouchEvent(Point(100, 200), is_down=True),
    )
    with self.patch_getprop():
      with self.assertRaisesRegex(
        ValueError, "Cannot interleave keyboard and touchscreen input events"
      ):
        self.platform.inject_input_events("default_keyboard", events)

  def test_inject_input_events_legacy_sdk_wait_only(self) -> None:
    events = (WaitEvent(dt.timedelta(milliseconds=150)),)
    with (
      self.patch_getprop(),
      mock.patch.object(self.platform, "sleep") as mock_sleep,
    ):
      self.platform.inject_input_events("default_keyboard", events)
    mock_sleep.assert_called_once_with(dt.timedelta(milliseconds=150))

  def test_has_root(self):
    self.expect_sh("id", result="uid=2000(shell) gid=2000(shell)")
    self.assertFalse(self.adb.has_root())
    self.expect_sh("id", result="uid=0(root)n gid=0(root)")
    self.assertTrue(self.adb.has_root())

  def test_version(self):
    version_str = "13 (Tiramisu)"
    self.expect_sh("getprop ro.build.description", result=version_str)
    version = self.platform.version
    self.assertSequenceEqual(version.parts, (13,))
    self.assertEqual(version.version_str, version_str)
    self.assertIs(version, self.platform.version)

  def test_version_long(self):
    version_str = "oriole-user 13 TQ3A.230805.001 10452339 release-keys"
    self.expect_sh("getprop ro.build.description", result=version_str)
    version = self.platform.version
    self.assertSequenceEqual(version.parts, (13,))
    self.assertEqual(version.version_str, version_str)
    self.assertIs(version, self.platform.version)

  def test_device(self):
    self.expect_sh("getprop ro.product.model", result="Pixel 999")
    self.assertEqual(self.platform.model, "Pixel 999")
    # Subsequent calls are cached.
    self.assertEqual(self.platform.model, "Pixel 999")

  def test_cpu(self):
    self.expect_sh("getprop dalvik.vm.isa.arm.variant", result="cortex-a999")
    self.expect_sh("getprop ro.board.platform", result="msmnile")
    cpu_info = "processor       : 0\nprocessor       : 1"
    self.expect_sh(
      "grep -E 'processor|core id|physical id' /proc/cpuinfo", result=cpu_info
    )
    self.assertEqual(self.platform.cpu, "cortex-a999 msmnile 2 cores")
    # Subsequent calls are cached.
    self.assertEqual(self.platform.cpu, "cortex-a999 msmnile 2 cores")

  def test_cpu_detailed(self):
    self.expect_sh("getprop dalvik.vm.isa.arm.variant", result="cortex-a999")
    self.expect_sh("getprop ro.board.platform", result="msmnile")
    cpu_info = "processor       : 0\nprocessor       : 1"
    self.expect_sh(
      "grep -E 'processor|core id|physical id' /proc/cpuinfo", result=cpu_info
    )
    self.assertEqual(self.platform.cpu, "cortex-a999 msmnile 2 cores")
    # Subsequent calls are cached.
    self.assertEqual(self.platform.cpu, "cortex-a999 msmnile 2 cores")

  def test_adb(self):
    self.assertIs(self.platform.adb, self.adb)

  def test_device_config(self):
    self.expect_sh("cmd uimode night", result="Night mode: no\n")
    self.expect_sh(
      "cmd device_config list",
      result="accessibility/font_scale=1.0\ntop_level=true",
    )
    self.expect_sh(
      "getprop",
      result="[ro.product.model]: [Pixel 10]\n[ro.build.version.sdk]: [34]",
    )
    self.expect_sh(
      "settings list global",
      result="stay_on_while_plugged_in=3\nanimator_duration_scale=0.0",
    )
    self.expect_sh(
      "settings list secure",
      result="immersive_mode_confirmations=confirmed\nlong_press_timeout=400",
    )
    self.expect_sh(
      "settings list system",
      result="screen_brightness=100\nscreen_off_timeout=60000",
    )
    self.assertEqual(
      self.platform.device_config(),
      {
        "android": {
          "cmd": {
            "uimode": {
              "night": "no",
            },
          },
          "device_config": {
            "accessibility/font_scale": "1.0",
            "top_level": "true",
          },
          "getprop": {
            "ro.product.model": "Pixel 10",
            "ro.build.version.sdk": "34",
          },
          "settings": {
            "global": {
              "stay_on_while_plugged_in": "3",
              "animator_duration_scale": "0.0",
            },
            "secure": {
              "immersive_mode_confirmations": "confirmed",
              "long_press_timeout": "400",
            },
            "system": {
              "screen_brightness": "100",
              "screen_off_timeout": "60000",
            },
          },
        },
      },
    )

  def test_is_installed(self):
    package_name = "com.example.app"
    self.expect_sh(
      f"pm path {package_name}",
      result=f"package:/data/app/{package_name}-1/base.apk\n",
    )
    self.assertTrue(self.adb.is_installed(package_name))

  def test_is_installed_false(self):
    package_name = "com.example.non_existent"
    # pm path returns returncode 1 if not found.
    self.expect_sh(
      f"pm path {package_name}", result=ShResult(returncode=1, result="")
    )
    self.assertFalse(self.adb.is_installed(package_name))

  def test_machine_unknown(self):
    self.expect_sh("getprop ro.product.cpu.abi", result="arm37-XXX")
    with self.assertRaises(ValueError) as cm:
      self.assertEqual(self.platform.machine, MachineArch.ARM_64)
    self.assertIn("arm37-XXX", str(cm.exception))

  def test_home_and_tilde_lookups_raise_runtime_error(self):
    test_binary_home = "~/crossbench-non-existing-test-binary"

    with self.assertRaisesRegex(RuntimeError, "home dir"):
      self.platform.home()

    with self.assertRaisesRegex(RuntimeError, "home dir"):
      self.platform.expanduser(test_binary_home)

    with self.assertRaisesRegex(RuntimeError, "home dir"):
      self.platform.which(test_binary_home)

    self.assertIsNone(self.platform.lookup_binary_override(test_binary_home))

  def test_machine_arm64(self):
    self.expect_sh("getprop ro.product.cpu.abi", result="arm64-v8a")
    self.assertEqual(self.platform.machine, MachineArch.ARM_64)
    # Subsequent calls are cached.
    self.assertEqual(self.platform.machine, MachineArch.ARM_64)

  def test_machine_arm32(self):
    self.expect_sh("getprop ro.product.cpu.abi", result="armeabi-v7a")
    self.assertEqual(self.platform.machine, MachineArch.ARM_32)
    # Subsequent calls are cached.
    self.assertEqual(self.platform.machine, MachineArch.ARM_32)

  def test_app_path_to_package_invalid_path(self):
    path = pathlib.Path("path/to/app.bin")
    with self.assertRaises(ValueError) as cm:
      self.platform.app_path_to_package(path)
    self.assertIn(str(self.platform.path(path)), str(cm.exception))

  def test_app_path_to_package_not_installed(self):
    with self.assertRaises(ValueError) as cm:
      self.expect_sh(
        "cmd package list packages",
        result=(
          "package:com.google.android.wifi.resources\n"
          "package:com.google.android.GoogleCamera"
        ),
      )
      self.platform.app_path_to_package(pathlib.Path("com.custom.app"))
    self.assertIn("com.custom.app", str(cm.exception))
    self.assertIn("not installed", str(cm.exception))

  def test_app_path_to_package(self):
    path = pathlib.Path("com.custom.app")
    self.expect_sh(
      "cmd package list packages",
      result=(
        "package:com.google.android.wifi.resources\npackage:com.custom.app"
      ),
    )
    self.assertEqual(self.platform.app_path_to_package(path), "com.custom.app")

  def test_app_path_to_package_apk(self):
    path = self.create_file("test.apk")
    aapt_bin = pathlib.Path("/usr/bin/aapt")
    self.fs.create_file(aapt_bin)
    self.host_platform.expect_sh(
      aapt_bin,
      "dump",
      "badging",
      path,
      result=(
        "package: name='com.example.app' versionCode='1' versionName='1.0'"
      ),
    )
    with mock.patch(
      "crossbench.plt.android_adb.Binaries.AAPT.search", return_value=aapt_bin
    ):
      self.assertEqual(
        self.platform.app_path_to_package(path), "com.example.app"
      )

  def test_app_path_to_package_apk_fallback(self):
    # No aapt binary
    path = self.host_platform.path("test.apk")
    apk_data = io.BytesIO()
    with zipfile.ZipFile(apk_data, "w") as apk_zip:
      apk_zip.writestr(
        "AndroidManifest.xml", self._create_axml("com.example.app")
      )
    self.fs.create_file(path, contents=apk_data.getvalue())

    self.assertEqual(self.platform.app_path_to_package(path), "com.example.app")

  def test_app_path_to_package_apks_fallback(self):
    # No aapt binary
    path = self.host_platform.path("test.apks")

    # Create a base.apk
    base_apk_buffer = io.BytesIO()
    with zipfile.ZipFile(base_apk_buffer, "w") as base_apk_zip:
      base_apk_zip.writestr(
        "AndroidManifest.xml", self._create_axml("com.example.apks")
      )
    base_apk_data = base_apk_buffer.getvalue()

    # Create the .apks bundle
    apks_buffer = io.BytesIO()
    with zipfile.ZipFile(apks_buffer, "w") as apks_zip:
      apks_zip.writestr("base.apk", base_apk_data)
    apks_data = apks_buffer.getvalue()

    self.fs.create_file(path, contents=apks_data)

    self.assertEqual(
      self.platform.app_path_to_package(path), "com.example.apks"
    )

  def test_app_path_to_package_apk_aapt_error(self):
    path = self.create_file("test.apk")
    aapt_bin = pathlib.Path("/usr/bin/aapt")
    self.fs.create_file(aapt_bin)
    self.host_platform.expect_sh(
      aapt_bin, "dump", "badging", path, result="some other output"
    )
    with mock.patch(
      "crossbench.plt.android_adb.Binaries.AAPT.search", return_value=aapt_bin
    ):
      with self.assertRaisesRegex(
        ValueError, "Could not find package name in aapt output"
      ):
        self.platform.app_path_to_package(path)

  def test_app_path_to_package_apk_all_fail(self):
    # No aapt binary
    path = self.host_platform.path("test.apk")
    apk_buffer = io.BytesIO()
    with zipfile.ZipFile(apk_buffer, "w") as apk_zip:
      apk_zip.writestr("AndroidManifest.xml", b"no package name here")
    self.fs.create_file(path, contents=apk_buffer.getvalue())

    with self.assertRaisesRegex(
      ValueError, "Invalid Android Binary XML header"
    ):
      self.platform.app_path_to_package(path)

  def test_app_path_to_package_apk_all_fail_invalid_pool(self):
    # Valid header, but wrong chunk type for String Pool
    path = self.host_platform.path("test.apk")
    # AXML header (8 bytes) + chunk header (8 bytes)
    # chunk: type=0xFFFF (invalid), header_size=8, chunk_size=8
    invalid_axml = struct.pack(
      "<HHL HH L", RES_XML_TYPE, 0x0008, 16, 0xFFFF, 8, 8
    )
    apk_buffer = io.BytesIO()
    with zipfile.ZipFile(apk_buffer, "w") as apk_zip:
      apk_zip.writestr("AndroidManifest.xml", invalid_axml)
    self.fs.create_file(path, contents=apk_buffer.getvalue())

    with self.assertRaisesRegex(ValueError, "Expected String Pool chunk"):
      self.platform.app_path_to_package(path)

  def test_app_version(self):
    path = pathlib.Path("com.custom.app")
    self.expect_sh("cmd package list packages", result="package:com.custom.app")
    self.expect_sh("dumpsys package com.custom.app", result="versionName=9.999")
    self.assertEqual(self.platform.app_version(path), "9.999")

  def test_app_version_unknown(self):
    path = pathlib.Path("com.custom.app")
    self.expect_sh("cmd package list packages", result="package:com.custom.app")
    self.expect_sh("dumpsys package com.custom.app", result="something")
    with self.assertRaises(ValueError) as cm:
      self.platform.app_version(path)
    self.assertIn("something", str(cm.exception))
    self.assertIn("com.custom.app", str(cm.exception))

  def test_get_relative_cpu_speed(self):
    self.assertGreater(self.platform.get_relative_cpu_speed(), 0)

  def test_thermal_status(self):
    self.expect_sh(
      "dumpsys thermalservice", result="HAL Ready: true\nThermal Status: 2\n"
    )
    self.assertIs(self.platform.thermal_status(), ThermalStatus.MODERATE)

    self.expect_sh("dumpsys thermalservice", result="HAL Ready: false\n")
    self.assertIs(self.platform.thermal_status(), ThermalStatus.UNAVAILABLE)

    with self.assertRaises(NotImplementedError):
      self.host_platform.thermal_status()

  def test_hal_temperature_and_thermal_state(self) -> None:
    dumpsys_output = (
      "HAL Ready: true\n"
      "Thermal Status: 1\n"
      "Cached temperatures:\n"
      "  Temperature{mValue=99.9, mType=0, mName=soc_therm, mStatus=0}\n"
      "Current temperatures from HAL:\n"
      "  Temperature{mValue=NaN, mType=0, mName=soc_therm, mStatus=0}\n"
      "  Temperature{mValue=31.2, mType=0, mName=soc_therm, mStatus=0}\n"
      "  Temperature{mValue=35.4, mType=0, mName=soc_therm, mStatus=1}\n"
      "  Temperature{mValue=Infinity, mType=0, mName=soc_therm, mStatus=0}\n"
      "Current cooling devices from HAL:\n"
      "  Temperature{mValue=99.0, mType=0, mName=soc_therm, mStatus=0}\n"
    )
    self.expect_sh("dumpsys thermalservice", result=dumpsys_output)
    temp = self.platform.hal_temperature()
    assert temp is not None
    self.assertAlmostEqual(temp, 35.4)

    self.expect_sh("dumpsys thermalservice", result=dumpsys_output)
    self.assertEqual(
      self.platform.get_thermal_state(), (ThermalStatus.LIGHT, 35.4)
    )

    invalid_temps_output = (
      "HAL Ready: true\n"
      "Thermal Status: 0\n"
      "Current temperatures from HAL:\n"
      "  Temperature{mValue=0.0, mType=0, mName=soc_therm, mStatus=0}\n"
      "  Temperature{mValue=-5.0, mType=0, mName=soc_therm, mStatus=0}\n"
      "  Temperature{mValue=NaN, mType=0, mName=soc_therm, mStatus=0}\n"
    )
    self.expect_sh("dumpsys thermalservice", result=invalid_temps_output)
    self.assertIsNone(self.platform.hal_temperature())

    self.expect_sh(
      "dumpsys thermalservice", result="HAL Ready: false\nThermal Status: -1\n"
    )
    self.assertEqual(
      self.platform.get_thermal_state(), (ThermalStatus.UNAVAILABLE, None)
    )
    multi_sensor_output = (
      "HAL Ready: true\n"
      "Thermal Status: 0\n"
      "Current temperatures from HAL:\n"
      "  Temperature{mValue=31.0, mType=0, mName=CPU0, mStatus=0}\n"
      "  Temperature{mValue=36.8, mType=0, mName=CPU4, mStatus=0}\n"
      "  Temperature{mValue=45.0, mType=0, mName=BATTERY, mStatus=0}\n"
    )
    self.expect_sh("dumpsys thermalservice", result=multi_sensor_output)
    multi_temp = self.platform.hal_temperature(re.compile(r"CPU[0-7]"))
    assert multi_temp is not None
    self.assertAlmostEqual(multi_temp, 36.8)
    with self.assertRaises(NotImplementedError):
      self.host_platform.hal_temperature()
    with self.assertRaises(NotImplementedError):
      self.host_platform.get_thermal_state()

  def test_check_autobrightness(self):
    self.assertTrue(self.platform.check_autobrightness())

  def get_main_display_brightness(self):
    display_info = (
      "BrightnessSynchronizer\n"
      "mLatestFloatBrightness=0.5\n"
      "mLatestIntBrightness=128\n"
      "mPendingUpdate=null"
    )
    self.expect_sh("dumpsys", "display", result=display_info)
    self.assertEqual(self.platform.get_main_display_brightness(), 50)
    # Values are not cached
    display_info = (
      "BrightnessSynchronizer\n"
      "mLatestFloatBrightness=1.0\n"
      "mLatestIntBrightness=255\n"
      "mPendingUpdate=null"
    )
    self.expect_sh("dumpsys", "display", result=display_info)
    self.assertEqual(self.platform.get_main_display_brightness(), 100)

  def test_which_empty_path(self):
    with self.assertRaises(ValueError):
      self.platform.which("")
    with self.assertRaises(ValueError):
      self.platform.which(pathlib.Path())

  def test_search_binary_empty_path(self):
    with self.assertRaises(ValueError) as cm:
      self.platform.search_binary(pathlib.Path())
    self.assertIn("empty path", str(cm.exception))
    with self.assertRaises(ValueError) as cm:
      self.platform.search_binary("")
    self.assertIn("empty path", str(cm.exception))

  def test_search_binary(self):
    ls_path = self.platform.path("/system/bin/ls")
    self.expect_sh("which ls", result=str(ls_path))
    self.expect_path_check("-e", ls_path)
    path = self.platform.search_binary("ls")
    self.assertEqual(str(path), str(ls_path))

  def test_binary_lookup_override(self):
    # Overriding the default test for android.
    ls_path = self.platform.path("ls")
    override_path = self.platform.path("/root/sbin/ls")
    # override_binary checks if the result binary exists.
    self.expect_sh(f"which {override_path}", result=str(override_path))
    self.expect_path_check("-e", override_path)
    with self.platform.override_binary(ls_path, override_path):
      path = self.platform.search_binary("ls")
      self.assertEqual(path, override_path)

  def test_search_binary_app_package_non(self):
    self.expect_sh("which com.google.chrome", result="")
    self.expect_sh("cmd package list packages", result="")
    path = self.platform.search_binary("com.google.chrome")
    self.assertIsNone(path)

    self.expect_sh("which com.google.chrome", result="")
    self.expect_sh(
      "cmd package list packages", result="package:com.google.chrome"
    )
    path = self.platform.search_binary("com.google.chrome")
    self.assertEqual(path, pathlib.PurePosixPath("com.google.chrome"))

  def test_search_binary_app_package_lookup_override(self):
    chrome_package = self.platform.path("com.google.chrome")
    chrome_dev_package = self.platform.path("com.chrome.dev")
    self.expect_sh(f"which {chrome_dev_package}", result="")
    self.expect_sh("cmd package list packages", result="package:com.chrome.dev")
    with self.platform.override_binary(chrome_package, chrome_dev_package):
      path = self.platform.search_binary(chrome_package)
      self.assertEqual(chrome_dev_package, path)

  def test_override_binary_non_existing_package(self):
    chrome_package = self.platform.path("com.google.chrome")
    chrome_dev_package = self.platform.path("com.chrome.dev")
    self.expect_sh(f"which {chrome_dev_package}", result="")
    self.expect_sh("cmd package list packages", result="")
    with self.assertRaises(ValueError) as cm:
      with self.platform.override_binary(chrome_package, chrome_dev_package):
        pass
    self.assertIn(str(chrome_package), str(cm.exception))
    self.assertIn(str(chrome_dev_package), str(cm.exception))

  def test_home(self):
    # not implemented yet
    with self.assertRaises(RuntimeError):
      self.platform.home()

  def test_get_main_display_brightness(self):
    self.expect_sh("dumpsys display", result=DUMPSYS_DISPLAY_OUTPUT)
    brightness = self.platform.get_main_display_brightness()
    self.assertEqual(brightness, 16)

  def test_iterdir(self):
    self.expect_path_check("-d", "parent_dir/child_dir")
    self.expect_sh("ls -1 parent_dir/child_dir", result="file1\nfile2\n")

    self.assertSetEqual(
      set(self.platform.iterdir(pth.AnyWindowsPath("parent_dir\\child_dir"))),
      {
        pth.AnyPosixPath("parent_dir/child_dir/file1"),
        pth.AnyPosixPath("parent_dir/child_dir/file2"),
      },
    )

  def test_cat_file(self):
    self.expect_sh("cat path/to/a/file")
    self.platform.cat(self.platform.path("path/to/a/file"))
    self.expect_sh("cat 'path/with a space/to/a/file'")
    self.platform.cat(self.platform.path("path/with a space/to/a/file"))

  def test_sh_input(self):
    self.expect_sh("cat", result="hello world")
    hello_world = self.platform.sh_stdout("cat", input=b"hello world")
    self.assertEqual(hello_world, "hello world")

    self.expect_sh("cat", result=b"hello world bytes")
    hello_world_bytes = self.platform.sh_stdout_bytes(
      "cat", input=b"hello world bytes"
    )
    self.assertEqual(hello_world_bytes, b"hello world bytes")

  def test_sh_shell_invalid(self):
    with self.assertRaisesRegex(ValueError, "shell=True"):
      self.platform.sh_stdout("ls", "folder with space", shell=True)

  def test_sh_shell(self):
    self.expect_sh("ls sdcard", result="FILE1\nFILE2\n")
    self.assertEqual(self.platform.sh_stdout("ls", "sdcard"), "FILE1\nFILE2\n")

    self.expect_sh("ls 'folder with space'", result="FOLDER\n")
    self.assertEqual(
      self.platform.sh_stdout("ls", "folder with space"), "FOLDER\n"
    )

    self.expect_sh("'ls foo && ls bar'", result="FILE1\nFILE2\n")
    self.assertEqual(
      self.platform.sh_stdout("ls foo && ls bar"), "FILE1\nFILE2\n"
    )

    self.expect_sh("ls foo && ls bar", result="FILE1\nFILE2\n")
    self.assertEqual(
      self.platform.sh_stdout("ls foo && ls bar", shell=True), "FILE1\nFILE2\n"
    )

    self.expect_sh("ls foo '&&' ls bar", result="FILE1\nFILE2\n")
    self.assertEqual(
      self.platform.sh_stdout("ls", "foo", "&&", "ls", "bar"), "FILE1\nFILE2\n"
    )

  def test_port_forward_default(self):
    # Closing the default port-manager happens in the atexit handler.
    self.expect_adb("forward", "tcp:0", "tcp:33221", result="666")
    self.platform.ports.forward(0, 33221)
    self.expect_adb("forward", "--remove", "tcp:666")
    self.platform.ports.stop_forward(666)

  def test_port_forward(self):
    self.expect_adb("forward", "tcp:0", "tcp:33221", result="666")
    self.expect_adb("forward", "--remove", "tcp:666")
    with self.platform.ports.nested() as ports:
      port = ports.forward(0, 33221)
      self.assertEqual(port, 666)
      # Cannot forward the same ports in a nested scope.
      with self.platform.ports.nested() as ports_2:
        with self.assertRaises(PortForwardException):
          ports_2.forward(666, 33221)
      ports.stop_forward(port)
      with self.assertRaises(PortForwardException):
        ports.stop_forward(port)

  def test_port_forward_auto_close(self):
    self.expect_adb("forward", "tcp:0", "tcp:33221", result="666")
    self.expect_adb("forward", "--remove", "tcp:666")
    with self.platform.ports.nested() as ports:
      port = ports.forward(0, 33221)
      self.assertEqual(port, 666)

  def test_reverse_port_forward_default(self):
    self.expect_adb("reverse", "tcp:0", "tcp:33221", result="666")
    self.platform.ports.reverse_forward(0, 33221)
    self.expect_adb("reverse", "--remove", "tcp:666")
    self.platform.ports.stop_reverse_forward(666)

  def test_reverse_port_forward(self):
    with self.platform.ports.nested() as ports:
      self.expect_adb("reverse", "tcp:0", "tcp:33221", result="666")
      self.expect_adb("reverse", "--remove", "tcp:666")
      port = ports.reverse_forward(0, 33221)
      self.assertEqual(port, 666)
      # Cannot forward the same ports in a nested scope.
      with self.platform.ports.nested() as ports_2:
        with self.assertRaises(PortForwardException):
          ports_2.reverse_forward(666, 33221)
      ports.stop_reverse_forward(port)
      with self.assertRaises(PortForwardException):
        ports.stop_reverse_forward(port)

  def test_reverse_port_forward_nested_auto_close(self):
    self.expect_adb("reverse", "tcp:0", "tcp:33300", result="333")
    self.expect_adb("reverse", "tcp:0", "tcp:33221", result="666")
    self.expect_adb("reverse", "--remove", "tcp:666")
    self.expect_adb("reverse", "--remove", "tcp:333")
    with self.platform.ports.nested() as ports_1:
      port = ports_1.reverse_forward(0, 33300)
      self.assertEqual(port, 333)
      with self.platform.ports.nested() as ports_2:
        port = ports_2.reverse_forward(0, 33221)
        self.assertEqual(port, 666)

  def test_reverse_port_forward_auto_close(self):
    self.expect_adb("reverse", "tcp:0", "tcp:33221", result="666")
    self.expect_adb("reverse", "--remove", "tcp:666")
    with self.platform.ports.nested() as ports:
      port = ports.reverse_forward(0, 33221)
      self.assertEqual(port, 666)

  def test_port_forward_invalid_adb(self):
    with self.platform.ports.nested() as ports:
      with self.assertRaisesRegex(argparse.ArgumentTypeError, "remote_port"):
        ports.forward(1111, 0)

  def test_reverse_port_forward_invalid_adb(self):
    with self.platform.ports.nested() as ports:
      with self.assertRaisesRegex(argparse.ArgumentTypeError, "local_port"):
        ports.reverse_forward(1111, 0)

  def test_display_resolution(self):
    self.expect_sh(
      "dumpsys window displays --proto", result=DUMPSYS_WINDOW_DISPLAYS_OUTPUT
    )
    resolution = self.platform.display_resolution()
    self.assertEqual(resolution, DisplayResolution(1920, 1080))
    self.assertEqual(resolution.width, 1920)
    self.assertEqual(resolution.height, 1080)

  def test_landscape_device_config_desktop(self) -> None:
    self.expect_sh(
      "getprop ro.build.characteristics", result="desktop,nosdcard"
    )
    self.assertTrue(self.platform.is_desktop)
    self.expect_sh(
      "dumpsys window displays --proto",
      result=self._create_displays_proto((0, 1920, 1200, 0)),
    )
    self.assertEqual(
      self.platform.landscape_device_config(),
      self._locked_rotation_config([0, 2, "null"]),
    )

  def test_landscape_device_config_missing_default_display(self) -> None:
    for proto in (
      self._create_displays_proto(),
      self._create_displays_proto((1, 1920, 1200, 0)),
    ):
      with self.subTest(proto_len=len(proto)):
        self.expect_sh("dumpsys window displays --proto", result=proto)
        with self.assertRaisesRegex(ValueError, "Default display"):
          self.platform.landscape_device_config()

  def test_landscape_device_config_invalid_dimensions(self) -> None:
    for width, height in ((0, 0), (1920, 0), (0, 1080)):
      with self.subTest(width=width, height=height):
        self.expect_sh(
          "dumpsys window displays --proto",
          result=self._create_displays_proto((0, width, height, 0)),
        )
        with self.assertRaisesRegex(
          ValueError, "Invalid logical display dimensions"
        ):
          self.platform.landscape_device_config()

  def test_landscape_device_config_naturally_portrait(self) -> None:
    cases: tuple[tuple[int, int, int], ...] = (
      (1080, 2404, 0),
      (2404, 1080, 1),
      (1080, 2404, 2),
      (2404, 1080, 3),
    )
    for width, height, rotation in cases:
      with self.subTest(width=width, height=height, rotation=rotation):
        self.expect_sh(
          "dumpsys window displays --proto",
          result=self._create_displays_proto((0, width, height, rotation)),
        )
        self.assertEqual(
          self.platform.landscape_device_config(),
          self._locked_rotation_config([1, 3]),
        )

  def test_landscape_device_config_naturally_landscape(self) -> None:
    cases: tuple[tuple[int, int, int], ...] = (
      (1920, 1200, 0),
      (1200, 1920, 1),
      (1920, 1200, 2),
      (1200, 1920, 3),
    )
    for width, height, rotation in cases:
      with self.subTest(width=width, height=height, rotation=rotation):
        self.expect_sh(
          "dumpsys window displays --proto",
          result=self._create_displays_proto((0, width, height, rotation)),
        )
        self.assertEqual(
          self.platform.landscape_device_config(),
          self._locked_rotation_config([0, 2, "null"]),
        )

  def test_landscape_device_config_uses_default_display(self) -> None:
    self.expect_sh(
      "dumpsys window displays --proto",
      result=self._create_displays_proto(
        (1, 1920, 1200, 0),
        (0, 1600, 2560, 0),
        (10, 1920, 1080, 0),
      ),
    )
    self.assertEqual(
      self.platform.landscape_device_config(),
      self._locked_rotation_config([1, 3]),
    )

  def test_user_id(self):
    self.expect_sh("am get-current-user", result="10")
    self.assertEqual(self.platform.user_id(), 10)

  def test_process_meminfo_no_process(self):
    self.expect_sh(
      "dumpsys -T 10000 meminfo --proto --package com.android.chrome",
      result=b"",
    )
    meminfo = self.platform.process_meminfo("com.android.chrome")
    self.assertEqual(len(meminfo), 0)

  def test_process_meminfo(self):
    self.expect_sh(
      "dumpsys -T 10000 meminfo --proto --package com.android.chrome",
      result=DUMPSYS_MEMINFO_OUTPUT,
    )
    meminfo = self.platform.process_meminfo("com.android.chrome")
    self.assertEqual(len(meminfo), 4)

    privileged_process = "com.android.chrome:privileged_process0"
    sandbox_prefix = (
      "com.android.chrome:sandboxed_process0:org.chromium."
      "content.app.SandboxedProcessService0:"
    )
    self.assertSequenceEqual(
      meminfo,
      [
        ProcessMeminfo(
          20533,
          privileged_process,
          37794,
          186356,
          203,
          java_heap_pss_kb=1656,
          native_heap_pss_kb=3468,
          graphics_pss_kb=0,
          dalvik_heap_alloc_kb=1821,
          native_heap_alloc_kb=6721,
          view_instance_count=0,
          view_root_instance_count=0,
          activity_instance_count=0,
          local_binder_object_count=7,
        ),
        ProcessMeminfo(
          20527,
          f"{sandbox_prefix}0",
          49907,
          184636,
          245,
          java_heap_pss_kb=740,
          native_heap_pss_kb=1516,
          graphics_pss_kb=0,
          dalvik_heap_alloc_kb=1740,
          native_heap_alloc_kb=5503,
          view_instance_count=0,
          view_root_instance_count=0,
          activity_instance_count=0,
          local_binder_object_count=2,
        ),
        ProcessMeminfo(
          20596,
          f"{sandbox_prefix}1",
          30679,
          156928,
          244,
          java_heap_pss_kb=740,
          native_heap_pss_kb=1532,
          graphics_pss_kb=0,
          dalvik_heap_alloc_kb=1740,
          native_heap_alloc_kb=5502,
          view_instance_count=0,
          view_root_instance_count=0,
          activity_instance_count=0,
          local_binder_object_count=2,
        ),
        ProcessMeminfo(
          20438,
          "com.android.chrome",
          200986,
          412436,
          148,
          java_heap_pss_kb=17780,
          native_heap_pss_kb=25596,
          graphics_pss_kb=0,
          dalvik_heap_alloc_kb=16084,
          native_heap_alloc_kb=26383,
          view_instance_count=346,
          view_root_instance_count=1,
          activity_instance_count=1,
          local_binder_object_count=157,
        ),
      ],
    )

  def test_process_meminfo_missing_optional_fields(self) -> None:
    proto_dump = activitymanagerservice_pb2.MemInfoDumpProto()
    app_proc = proto_dump.app_processes.add()
    app_proc.process_memory.pid = 42
    app_proc.process_memory.process_name = "com.android.chrome"
    app_proc.process_memory.total_heap.mem_info.total_pss_kb = 100
    app_proc.process_memory.total_heap.mem_info.total_rss_kb = 200
    app_proc.process_memory.total_heap.mem_info.dirty_swap_pss_kb = 30
    self.expect_sh(
      "dumpsys -T 10000 meminfo --proto --package com.android.chrome",
      result=proto_dump.SerializeToString(),
    )
    meminfo = self.platform.process_meminfo("com.android.chrome")
    self.assertSequenceEqual(
      meminfo,
      [ProcessMeminfo(42, "com.android.chrome", 100, 200, 30)],
    )

  def _package_dump_with_empty_entry(self) -> bytes:
    proto_dump = activitymanagerservice_pb2.MemInfoDumpProto()
    app_proc = proto_dump.app_processes.add()
    app_proc.process_memory.pid = 42
    app_proc.process_memory.process_name = "com.android.chrome"
    app_proc.process_memory.total_heap.mem_info.total_pss_kb = 100
    app_proc.process_memory.total_heap.mem_info.total_rss_kb = 200
    app_proc.process_memory.total_heap.mem_info.dirty_swap_pss_kb = 30
    proto_dump.app_processes.add()
    return proto_dump.SerializeToString()

  def test_process_meminfo_native_only_sandboxed_process(self) -> None:
    sandboxed_process = (
      "com.android.chrome:sandboxed_process0:org.chromium."
      "content.app.NativeOnlySandboxedProcessService0:7"
    )
    system_dump = activitymanagerservice_pb2.MemInfoDumpProto()
    for pid, label in (
      (42, "com.android.chrome"),
      (43, sandboxed_process),
      (44, "com.android.chrome_zygote_native"),
      (45, "com.android.chrome.beta:sandboxed_process0"),
      (46, "com.android.systemui"),
    ):
      system_dump.total_pss_by_process.add(
        tag="proc",
        label=label,
        id=pid,
        is_proc=True,
        pss_kb=pid * 10,
        rss_kb=pid * 20,
        swap_pss_kb=pid,
      )
    self.expect_sh(
      "dumpsys -T 10000 meminfo --proto --package com.android.chrome",
      result=self._package_dump_with_empty_entry(),
    )
    self.expect_sh(
      "dumpsys -T 10000 meminfo --proto",
      result=system_dump.SerializeToString(),
    )
    self.assertSequenceEqual(
      self.platform.process_meminfo("com.android.chrome"),
      [
        ProcessMeminfo(42, "com.android.chrome", 100, 200, 30),
        ProcessMeminfo(43, sandboxed_process, 430, 860, 43),
      ],
    )

  def test_process_meminfo_system_dump_timeout(self) -> None:
    self.expect_sh(
      "dumpsys -T 10000 meminfo --proto --package com.android.chrome",
      result=self._package_dump_with_empty_entry(),
    )
    self.expect_sh(
      "dumpsys -T 10000 meminfo --proto",
      result=DUMPSYS_MEMINFO_TIMEOUT_OUTPUT,
    )
    with self.assertRaises(TimeoutError):
      self.platform.process_meminfo("com.android.chrome")

  def test_process_meminfo_to_json_omits_unset_fields(self) -> None:
    minimal = ProcessMeminfo(1, "com.android.chrome", 10, 20, 30)
    self.assertDictEqual(
      minimal.to_json(),
      {
        "pid": 1,
        "name": "com.android.chrome",
        "pss_total": 10,
        "rss_total": 20,
        "swap_total": 30,
      },
    )

  def test_dump_java_heap_formats_integer_timeout(self) -> None:
    written_cfg: list[str] = []

    def fake_write_text(path: pth.AnyPathLike, content: str) -> None:
      del path
      written_cfg.append(content)

    self.expect_sh(
      "perfetto --config /data/misc/perfetto-configs/lbl.txtpb "
      "--txt --out /data/misc/perfetto-traces/lbl.trace.pb"
    )
    with (
      mock.patch.object(
        self.platform, "write_text", side_effect=fake_write_text
      ),
      mock.patch.object(self.platform, "rm") as mock_rm,
    ):
      result = self.platform.dump_java_heap(
        identifier="com.android.chrome",
        label="lbl",
        trace_buffer_size_kb=131072,
        timeout=dt.timedelta(seconds=30),
      )
    self.assertEqual(
      result, self.platform.path("/data/misc/perfetto-traces/lbl.trace.pb")
    )
    self.assertEqual(len(written_cfg), 1)
    self.assertIn("data_source_stop_timeout_ms: 30000\n", written_cfg[0])
    mock_rm.assert_called_once_with(
      self.platform.path("/data/misc/perfetto-configs/lbl.txtpb"),
      missing_ok=True,
    )

  def test_process_meminfo_timeout(self):
    self.expect_sh(
      "dumpsys -T 10000 meminfo --proto --package com.android.chrome",
      result=DUMPSYS_MEMINFO_TIMEOUT_OUTPUT,
    )

    with self.assertRaises(TimeoutError):
      self.platform.process_meminfo("com.android.chrome")

  def test_system_meminfo(self):
    self.expect_sh(
      "dumpsys -T 10000 meminfo", result=DUMPSYS_MEMINFO_SYSTEM_OUTPUT
    )
    meminfo = self.platform.system_meminfo()
    self.assertDictEqual(
      meminfo,
      {
        "total_ram_kb": 7698860.0,
        "cached_pss_kb": 2345.0,
        "cached_kernel_kb": 3456.0,
        "free_kb": 4567.0,
        "dma_buf_kb": 817715.0,
        "dma_buf_mapped_kb": 152.0,
        "dma_buf_unmapped_kb": 817563.0,
      },
    )

  def test_system_meminfo_no_dma_buf(self):
    self.expect_sh(
      "dumpsys -T 10000 meminfo",
      result=DUMPSYS_MEMINFO_SYSTEM_OUTPUT_NO_DMA_BUF,
    )
    meminfo = self.platform.system_meminfo()
    self.assertDictEqual(
      meminfo,
      {
        "total_ram_kb": 3486196.0,
        "cached_pss_kb": 2345.0,
        "cached_kernel_kb": 3456.0,
        "free_kb": 4567.0,
      },
    )

  def test_system_meminfo_timeout(self):
    self.expect_sh(
      "dumpsys -T 10000 meminfo", result=DUMPSYS_MEMINFO_TIMEOUT_OUTPUT
    )

    with self.assertRaises(TimeoutError):
      self.platform.system_meminfo()

  def test_system_memory_bytes(self):
    self.expect_sh(
      "dumpsys -T 10000 meminfo", result=DUMPSYS_MEMINFO_SYSTEM_OUTPUT
    )
    self.assertEqual(self.platform.system_memory_bytes, 7698860 * Size.KiB)

  def test_system_memory_bytes_padded_free_ram(self) -> None:
    self.expect_sh(
      "dumpsys -T 10000 meminfo", result=DUMPSYS_MEMINFO_SYSTEM_PADDED_OUTPUT
    )
    self.assertEqual(self.platform.system_memory_bytes, 2015244 * Size.KiB)

  def test_system_memory_bytes_missing(self):
    self.expect_sh("dumpsys -T 10000 meminfo", result=b"")
    with self.assertRaisesRegex(RuntimeError, "No 'Total RAM' line found"):
      self.platform.system_memory_bytes

  def test_doze(self):
    self.expect_sh("dumpsys deviceidle force-idle")
    self.platform.doze()

  def test_exit_doze(self):
    self.expect_sh("dumpsys deviceidle unforce")
    self.expect_sh("dumpsys battery reset")
    self.platform.exit_doze()

  def test_wakelock(self) -> None:
    for disabled_val in ("0\n", "null\n", ""):
      with self.subTest(stay_on=disabled_val):
        self.expect_sh(
          "settings get global stay_on_while_plugged_in", result=disabled_val
        )
        self.expect_sh("svc power stayon true")
        self.expect_sh("input keyevent KEYCODE_WAKEUP")
        self.expect_sh("svc power stayon false")
        with self.platform.wakelock():
          pass

  def test_wakelock_restores_on_exception(self) -> None:
    self.expect_sh("settings get global stay_on_while_plugged_in", result="0\n")
    self.expect_sh("svc power stayon true")
    self.expect_sh("input keyevent KEYCODE_WAKEUP")
    self.expect_sh("svc power stayon false")
    with (
      self.assertRaisesRegex(RuntimeError, "boom"),
      self.platform.wakelock(),
    ):
      raise RuntimeError("boom")

  def test_wakelock_already_enabled(self) -> None:
    for enabled_val in ("1\n", "2\n", "3\n", "7\n", "15\n"):
      with self.subTest(stay_on=enabled_val):
        self.expect_sh(
          "settings get global stay_on_while_plugged_in", result=enabled_val
        )
        self.expect_sh("input keyevent KEYCODE_WAKEUP")
        with self.platform.wakelock():
          pass

  def test_disable_secure_windows(self) -> None:
    self.expect_sh("settings put --user 0 secure disable_secure_windows 1")
    self.expect_sh("settings delete --user 0 secure disable_secure_windows")
    with self.platform.disable_secure_windows():
      pass

  def test_mute_audio(self) -> None:
    self.expect_sh("cmd audio is-stream-mute 3", result="false\n")
    self.expect_sh("cmd audio adj-mute 3")
    self.expect_sh("cmd audio adj-unmute 3")
    with self.platform.mute_audio():
      pass

  def test_mute_audio_restores_on_exception(self) -> None:
    self.expect_sh("cmd audio is-stream-mute 3", result="false\n")
    self.expect_sh("cmd audio adj-mute 3")
    self.expect_sh("cmd audio adj-unmute 3")
    with (
      self.assertRaisesRegex(RuntimeError, "boom"),
      self.platform.mute_audio(),
    ):
      raise RuntimeError("boom")

  def test_mute_audio_already_muted(self) -> None:
    self.expect_sh("cmd audio is-stream-mute 3", result="true\n")
    with self.platform.mute_audio():
      pass

  def test_mute_audio_unknown_state(self) -> None:
    for invalid_output in ("", "Unknown command\n"):
      with self.subTest(output=invalid_output):
        self.expect_sh("cmd audio is-stream-mute 3", result=invalid_output)
        with self.assertRaisesRegex(
          NotImplementedError, "Could not determine current audio mute state"
        ):
          with self.platform.mute_audio():
            pass

  def test_lock_screen(self):
    self.expect_sh("input keyevent KEYCODE_POWER")
    self.platform.lock_screen()

  def test_unlock_screen(self):
    self.expect_sh("input keyevent KEYCODE_WAKEUP")
    self.expect_sh("input keyevent KEYCODE_MENU")
    self.platform.unlock_screen()

  def test_launch_app(self) -> None:
    self.expect_sh("am start -W -n com.android.settings/.Settings")
    self.platform.launch_app("com.android.settings/.Settings")

  def test_launch_app_with_url(self) -> None:
    component = "com.android.chrome/com.google.android.apps.chrome.Main"
    self.expect_sh(
      f"am start -W -n {component} -a android.intent.action.VIEW "
      "-d https://example.com"
    )
    self.platform.launch_app(component, url="https://example.com")

  def test_set_screen_rotation(self) -> None:
    with self.assertRaises(ValueError):
      self.platform.set_screen_rotation(45)
    self.expect_sh("wm user-rotation", result="free\n")
    self.expect_sh("wm user-rotation lock 1")
    self.platform.set_screen_rotation(90)
    self.expect_sh("wm user-rotation lock 0")
    self.platform.set_screen_rotation(0)
    self.expect_sh("wm user-rotation free")
    self.platform.teardown()
    # Second teardown does not re-emit restore.
    self.platform.teardown()

  def test_set_screen_rotation_restores_locked_rotation(self) -> None:
    self.expect_sh("wm user-rotation", result="lock 2\n")
    self.expect_sh("wm user-rotation lock 1")
    self.platform.set_screen_rotation(90)
    self.expect_sh("wm user-rotation lock 2")
    self.platform.teardown()

  def test_set_screen_rotation_ignores_unparseable_initial_state(self) -> None:
    self.expect_sh("wm user-rotation", result="unknown\n")
    self.expect_sh("wm user-rotation lock 1")
    self.platform.set_screen_rotation(90)
    self.platform.teardown()
  def test_close_app(self) -> None:
    proto_out = self._create_activities_proto(
      (101, 1, "com.android.settings/.Settings"),
      (102, 1, "com.google.android.keep/.Browse"),
      (1000001, 2, "com.google.android.apps.nexuslauncher/.Launcher"),
    )
    self.expect_sh("dumpsys activity --proto activities", result=proto_out)
    self.expect_sh("am stack remove 101")
    self.platform.close_app("com.android.settings")

  def test_close_all_apps(self) -> None:
    proto_out = self._create_activities_proto(
      (101, 1, "com.android.chrome/com.google.android.apps.chrome.Main"),
      (102, 1, "com.android.settings/com.android.settings.Settings"),
      (103, 1, "com.google.android.keep/.Browse"),
      (104, 1, "com.google.android.setupwizard/.SetupWizardActivity"),
      (
        105,
        1,
        "com.google.android.desktop.setupwizard/.user.DesktopWelcomeActivity",
      ),
      (1000001, 2, "com.google.android.apps.nexuslauncher/.Launcher"),
    )
    self.expect_sh("dumpsys activity --proto activities", result=proto_out)
    self.expect_sh("am stack remove 101")
    self.expect_sh("am stack remove 102")
    self.expect_sh("am stack remove 103")
    self.platform.close_all_apps()

  def test_close_all_apps_with_oobe_bypass_disabled(self) -> None:
    platform = AndroidAdbPlatform(
      self.host_platform, self.DEVICE_ID, adb=self.adb, bypass_oobe=False
    )
    self.expect_sh("settings get global device_provisioned", result="0\n")
    platform.close_all_apps()

    proto_out = self._create_activities_proto(
      (101, 1, "com.android.chrome/com.google.android.apps.chrome.Main"),
    )
    self.expect_sh("settings get global device_provisioned", result="1\n")
    self.expect_sh("dumpsys activity --proto activities", result=proto_out)
    self.expect_sh("am stack remove 101")
    platform.close_all_apps()

  def test_google_accounts_filters_by_user(self) -> None:
    dumpsys_out = (
      "User UserInfo{0:System user:811}:\n"
      "  Accounts: 1\n"
      "    Account {name=sys@gmail.com, type=com.google}\n"
      "User UserInfo{10:Main:412}:\n"
      "  Accounts: 1\n"
      "    Account {name=ota@gmail.com, type=com.google}\n"
      "    Account {name=ota@gmail.com, type=com.google}\n"
    )
    self.expect_sh("dumpsys account", result=dumpsys_out)
    self.assertEqual(self.platform.adb.google_accounts("10"), ["ota@gmail.com"])

  def test_provision_google_account_reuses_matching_account(self) -> None:
    secret = GoogleUsernamePassword(
      "ota@gmail.com",
      "secret_pw",
      account_util_apk="gs://bucket/GoogleAccountUtil.apk",
    )
    self.expect_sh("am get-current-user", result="10\n")
    self.expect_sh("settings get global device_provisioned", result="1\n")
    self.expect_sh("am get-current-user", result="10\n")
    self.expect_sh("settings put --user 10 secure user_setup_complete 1")
    self.expect_sh(
      "dumpsys account",
      result=(
        "User UserInfo{10:Main:412}:\n"
        "  Accounts: 1\n"
        "    Account {name=ota@gmail.com, type=com.google}\n"
      ),
    )
    self.platform.provision_google_account(secret)

  def test_provision_google_account_replaces_mismatched_account(self) -> None:
    gcs_uri = "gs://bucket/GoogleAccountUtil.apk"
    secret = GoogleUsernamePassword(
      "new_ota@gmail.com", "secret_pw", account_util_apk=gcs_uri
    )
    self.expect_sh("am get-current-user", result="10\n")
    self.expect_sh("settings get global device_provisioned", result="1\n")
    self.expect_sh("am get-current-user", result="10\n")
    self.expect_sh("settings put --user 10 secure user_setup_complete 1")
    self.expect_sh(
      "dumpsys account",
      result=(
        "User UserInfo{10:Main:412}:\n"
        "  Accounts: 1\n"
        "    Account {name=old_ota@gmail.com, type=com.google}\n"
      ),
    )
    self.expect_sh("settings put global verifier_verify_adb_installs 0")
    self.expect_sh("settings put global package_verifier_enable 0")

    tmp_apk = pth.LocalPath("/tmp/account_util_test.apk")

    def fake_download(src: str, dst: pth.LocalPath) -> None:
      self.assertEqual(src, gcs_uri)
      self.assertEqual(dst, tmp_apk)
      self.fs.create_file(dst, st_size=100)

    self.host_platform.download_gcs_file = mock.MagicMock(
      side_effect=fake_download
    )
    self.expect_adb("install", "-r", "-g", "-d", str(tmp_apk))
    self.expect_sh(
      "am instrument --user 10 -w -r "
      "com.google.android.tradefed.account/.RemoveAccounts",
      result="INSTRUMENTATION_CODE: -1\n",
    )
    self.expect_sh(
      "am instrument --user 10 -w -r -e account new_ota@gmail.com "
      "-e password secret_pw -e sync false -e wait-for-checkin true "
      "com.google.android.tradefed.account/.AddAccount",
      result="INSTRUMENTATION_RESULT: result=SUCCESS\nINSTRUMENTATION_CODE: -1",
    )
    self.expect_adb("uninstall", "com.google.android.tradefed.account")
    with mock.patch.object(self.host_platform, "mktemp", return_value=tmp_apk):
      self.platform.provision_google_account(secret)
    self.assertFalse(self.host_platform.exists(tmp_apk))

  def test_provision_google_account_redacts_password_on_adb_failure(
    self,
  ) -> None:
    local_apk = pth.LocalPath("/tmp/GoogleAccountUtil.apk")
    self.fs.create_file(local_apk, st_size=100)
    secret = GoogleUsernamePassword(
      "ota@gmail.com", "top_secret_pw", account_util_apk=local_apk
    )
    self.expect_sh("am get-current-user", result="10\n")
    self.expect_sh("settings get global device_provisioned", result="1\n")
    self.expect_sh("am get-current-user", result="10\n")
    self.expect_sh("settings put --user 10 secure user_setup_complete 1")
    self.expect_sh("dumpsys account", result="User UserInfo{10:Main:412}:\n")
    self.expect_sh("settings put global verifier_verify_adb_installs 0")
    self.expect_sh("settings put global package_verifier_enable 0")
    self.expect_adb("install", "-r", "-g", "-d", str(local_apk))
    self.expect_sh(
      "am instrument --user 10 -w -r -e account ota@gmail.com "
      "-e password top_secret_pw -e sync false -e wait-for-checkin true "
      "com.google.android.tradefed.account/.AddAccount",
      result=ShResult("INSTRUMENTATION_FAILED", returncode=1),
    )
    self.expect_adb("uninstall", "com.google.android.tradefed.account")
    with self.assertRaises(RuntimeError) as ctx:
      self.platform.provision_google_account(secret)
    self.assertNotIn("top_secret_pw", str(ctx.exception))

  def test_provision_google_account_rejects_oobe_bypass_disabled(self) -> None:
    platform = AndroidAdbPlatform(
      self.host_platform, self.DEVICE_ID, adb=self.adb, bypass_oobe=False
    )
    secret = GoogleUsernamePassword(
      "ota@gmail.com",
      "secret_pw",
      account_util_apk="gs://bucket/GoogleAccountUtil.apk",
    )
    with self.assertRaisesRegex(ValueError, "bypass_oobe=True"):
      platform.provision_google_account(secret)

  def test_teardown_removes_provisioned_google_account(self) -> None:
    # No-op when no OS account was provisioned during this run.
    self.platform.teardown()

    local_apk = pth.LocalPath("/tmp/GoogleAccountUtil.apk")
    self.fs.create_file(local_apk, st_size=100)
    secret = GoogleUsernamePassword(
      "ota@gmail.com", "secret_pw", account_util_apk=local_apk
    )
    self.expect_sh("am get-current-user", result="10\n")
    self.expect_sh("settings get global device_provisioned", result="1\n")
    self.expect_sh("am get-current-user", result="10\n")
    self.expect_sh("settings put --user 10 secure user_setup_complete 1")
    self.expect_sh(
      "dumpsys account",
      result=(
        "User UserInfo{10:Main:412}:\n"
        "  Accounts: 1\n"
        "    Account {name=ota@gmail.com, type=com.google}\n"
      ),
    )
    self.platform.provision_google_account(secret)

    self.expect_sh("am get-current-user", result="10\n")
    self.expect_sh(
      "dumpsys account",
      result=(
        "User UserInfo{10:Main:412}:\n"
        "  Accounts: 1\n"
        "    Account {name=ota@gmail.com, type=com.google}\n"
      ),
    )
    self.expect_sh("settings put global verifier_verify_adb_installs 0")
    self.expect_sh("settings put global package_verifier_enable 0")
    self.expect_adb("install", "-r", "-g", "-d", str(local_apk))
    self.expect_sh(
      "am instrument --user 10 -w -r "
      "com.google.android.tradefed.account/.RemoveAccounts",
      result="INSTRUMENTATION_CODE: -1\n",
    )
    self.expect_adb("uninstall", "com.google.android.tradefed.account")
    self.platform.teardown()
    # Second teardown is a no-op.
    self.platform.teardown()

  def test_is_not_desktop(self) -> None:
    self.expect_sh("getprop ro.build.characteristics", result="nosdcard")
    self.assertFalse(self.platform.is_desktop)

  def test_get_role_holders(self) -> None:
    self.expect_sh("am get-current-user", result="10")
    self.expect_sh(
      "cmd role get-role-holders --user 10 android.app.role.BROWSER",
      result="com.android.chrome\n",
    )
    self.assertSequenceEqual(
      self.platform.adb.get_role_holders("android.app.role.BROWSER"),
      ["com.android.chrome"],
    )

  def test_add_role_holder(self) -> None:
    self.expect_sh("am get-current-user", result="10")
    self.expect_sh(
      "cmd role add-role-holder --user 10 android.app.role.BROWSER "
      "com.chrome.dev"
    )
    self.platform.adb.add_role_holder(
      "android.app.role.BROWSER", "com.chrome.dev"
    )

  def test_remove_role_holder(self) -> None:
    self.expect_sh("am get-current-user", result="10")
    self.expect_sh(
      "cmd role remove-role-holder --user 10 android.app.role.BROWSER "
      "com.chrome.dev"
    )
    self.platform.adb.remove_role_holder(
      "android.app.role.BROWSER", "com.chrome.dev"
    )

  def test_temporary_role_holder(self) -> None:
    self.expect_sh("am get-current-user", result="10")
    self.expect_sh(
      "cmd role get-role-holders --user 10 android.app.role.BROWSER",
      result="com.android.chrome\n",
    )
    self.expect_sh("am get-current-user", result="10")
    self.expect_sh(
      "cmd role add-role-holder --user 10 android.app.role.BROWSER "
      "com.chrome.dev"
    )
    self.expect_sh("am get-current-user", result="10")
    self.expect_sh(
      "cmd role add-role-holder --user 10 android.app.role.BROWSER "
      "com.android.chrome"
    )
    with self.platform.temporary_role_holder(
      "android.app.role.BROWSER", "com.chrome.dev"
    ):
      pass

  def test_temporary_role_holder_no_existing_holder(self) -> None:
    self.expect_sh("am get-current-user", result="10")
    self.expect_sh(
      "cmd role get-role-holders --user 10 android.app.role.BROWSER",
      result="\n",
    )
    self.expect_sh("am get-current-user", result="10")
    self.expect_sh(
      "cmd role add-role-holder --user 10 android.app.role.BROWSER "
      "com.android.chrome"
    )
    self.expect_sh("am get-current-user", result="10")
    self.expect_sh(
      "cmd role remove-role-holder --user 10 android.app.role.BROWSER "
      "com.android.chrome"
    )
    with self.platform.temporary_role_holder(
      "android.app.role.BROWSER", "com.android.chrome"
    ):
      pass

  def test_temporary_role_holder_already_held(self) -> None:
    self.expect_sh("am get-current-user", result="10")
    self.expect_sh(
      "cmd role get-role-holders --user 10 android.app.role.BROWSER",
      result="com.android.chrome\n",
    )
    with self.platform.temporary_role_holder(
      "android.app.role.BROWSER", "com.android.chrome"
    ):
      pass

  def test_users(self):
    self.expect_sh(
      "pm list users",
      result=(
        "Users:\n\tUserInfo{0:Owner:13} running\n\t"
        "UserInfo{10:Guest:10} running"
      ),
    )
    self.assertSequenceEqual(self.platform.adb.users(), ["0", "10"])

  def test_users_fallback(self):
    self.expect_sh("pm list users", result=ShResult(returncode=1))
    self.expect_sh("am get-current-user", result="10")
    self.assertSequenceEqual(self.platform.adb.users(), ["10"])

  def test_force_stop(self):
    self.expect_sh("pm list users", result="UserInfo{0:Owner:13}")
    self.expect_sh("am force-stop --user 0 com.example.app")
    self.platform.adb.force_stop("com.example.app")

  def test_force_stop_error(self):
    self.expect_sh("pm list users", result="UserInfo{0:Owner:13}")
    self.expect_sh(
      "am force-stop --user 0 com.example.app", result=ShResult(returncode=1)
    )
    self.platform.adb.force_stop("com.example.app")

  def test_force_clear(self):
    self.expect_sh("pm list users", result="UserInfo{10:Owner:13}")
    self.expect_sh("pm clear --user 10 com.example.app")
    self.platform.adb.force_clear("com.example.app")

  def test_force_clear_error(self):
    self.expect_sh("pm list users", result="UserInfo{10:Owner:13}")
    self.expect_sh(
      "pm clear --user 10 com.example.app", result=ShResult(returncode=1)
    )
    self.platform.adb.force_clear("com.example.app")

  def test_clear_debug_app(self):
    self.expect_sh("am clear-debug-app")
    self.platform.adb.clear_debug_app()

  def test_clear_debug_app_error(self):
    self.expect_sh("am clear-debug-app", result=ShResult(returncode=1))
    self.platform.adb.clear_debug_app()

  def test_killall(self):
    self.expect_sh("pkill com.example.app")
    self.platform.killall("com.example.app")

  def test_exists(self):
    self.expect_path_check("-e", "/data/local/tmp/file", exists=True)
    self.assertTrue(self.platform.exists("/data/local/tmp/file"))
    self.expect_path_check("-e", "/data/local/tmp/missing", exists=False)
    self.assertFalse(self.platform.exists("/data/local/tmp/missing"))

  def test_is_file(self):
    self.expect_path_check("-f", "/data/local/tmp/file", exists=True)
    self.assertTrue(self.platform.is_file("/data/local/tmp/file"))
    self.expect_path_check("-f", "/data/local/tmp/missing", exists=False)
    self.assertFalse(self.platform.is_file("/data/local/tmp/missing"))

  def test_is_dir(self):
    self.expect_path_check("-d", "/data/local/tmp/dir", exists=True)
    self.assertTrue(self.platform.is_dir("/data/local/tmp/dir"))
    self.expect_path_check("-d", "/data/local/tmp/missing", exists=False)
    self.assertFalse(self.platform.is_dir("/data/local/tmp/missing"))

  def test_gpu_vram_used_adreno(self):
    self.expect_path_check("-e", "/sys/class/kgsl/kgsl-3d0/page_alloc")
    self.expect_sh(
      "cat /sys/class/kgsl/kgsl-3d0/page_alloc",
      result=str(1024 * 1024 * 512),
    )
    vram = self.platform.gpu_vram_used()
    self.assertEqual(vram, {"adreno_gpu": 512.0})

  def test_gpu_vram_used_none(self):
    self.expect_path_check(
      "-e", "/sys/class/kgsl/kgsl-3d0/page_alloc", exists=False
    )
    vram = self.platform.gpu_vram_used()
    self.assertEqual(vram, {})

  def test_platform_version_cls(self):
    version = AndroidVersion.parse("13 (Tiramisu)")
    self.assertSequenceEqual(version.parts, (13,))
    self.assertEqual(version.version_str, "13 (Tiramisu)")
    with self.assertRaises(VersionParseError):
      AndroidVersion.parse("foo")

  def test_parse_binary_manifest_package_name_utf8(self):
    package_name = "org.chromium.chrome"
    axml_data = self._create_axml(package_name)
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
      z.writestr("AndroidManifest.xml", axml_data)
    with zipfile.ZipFile(b, "r") as z:
      with z.open("AndroidManifest.xml") as manifest_file:
        self.assertEqual(
          parse_binary_manifest_package_name(manifest_file.read()), package_name
        )

  def test_install_apks_resolves_bundletool(self) -> None:
    apks_path = self.create_file("app.apks")
    bundletool_jar = self.create_file("bundletool.jar")
    java_bin = self.create_file("jdk/bin/java")
    self.host_platform.expect_sh(
      java_bin,
      "-jar",
      bundletool_jar,
      "install-apks",
      f"--apks={apks_path}",
      f"--adb={self.adb._adb_bin}",
      f"--device-id={self.DEVICE_ID}",
    )
    with (
      mock.patch(
        "crossbench.plt.android_adb.Binaries.BUNDLETOOL.resolve",
        return_value=bundletool_jar,
      ),
      mock.patch(
        "crossbench.plt.android_adb.Binaries.JAVA.resolve",
        return_value=java_bin,
      ),
    ):
      self.adb.install_apks(apks_path)

    bundletool_bin = self.create_file("bundletool")
    self.host_platform.expect_sh(
      bundletool_bin,
      "install-apks",
      f"--apks={apks_path}",
      f"--adb={self.adb._adb_bin}",
      f"--device-id={self.DEVICE_ID}",
    )
    with mock.patch(
      "crossbench.plt.android_adb.Binaries.BUNDLETOOL.resolve",
      return_value=bundletool_bin,
    ):
      self.adb.install_apks(apks_path)

  def test_get_ui_element_rect(self) -> None:
    mock_ad = mock.MagicMock()
    mock_ui_obj = mock.MagicMock()
    mock_ui_obj.wait.exists.return_value = True
    bounds_mock = mock.MagicMock()
    bounds_mock.left = 10
    bounds_mock.top = 20
    bounds_mock.right = 110
    bounds_mock.bottom = 220
    mock_ui_obj.visible_bounds = bounds_mock
    mock_ad.ui.return_value = mock_ui_obj

    mock_context = mock.MagicMock()
    mock_context.__enter__.return_value = mock_ad
    mock_context.__exit__.return_value = None

    with mock.patch.object(
      self.platform, "uiautomator_device", return_value=mock_context
    ) as mock_uiautomator:
      ui_selector = UiSelectorConfig(text="Click me")
      rect = self.platform.get_ui_element_rect(ui_selector)
      self.assertEqual(rect.origin, Point(10, 20))
      self.assertEqual(rect.width, 100)
      self.assertEqual(rect.height, 200)
      self.assertEqual(rect.middle, Point(60, 120))
      mock_uiautomator.assert_called_once_with(root_device=False)
      mock_ad.ui.assert_called_once_with(text="Click me")
      mock_ui_obj.wait.exists.assert_called_once()

  def test_get_ui_element_rect_not_found_raises(self) -> None:
    mock_ad = mock.MagicMock()
    mock_ui_obj = mock.MagicMock()
    mock_ui_obj.wait.exists.return_value = False
    mock_ad.ui.return_value = mock_ui_obj

    mock_context = mock.MagicMock()
    mock_context.__enter__.return_value = mock_ad
    mock_context.__exit__.return_value = None

    with mock.patch.object(
      self.platform, "uiautomator_device", return_value=mock_context
    ):
      ui_selector = UiSelectorConfig(text="Click me")
      with self.assertRaises(ElementNotFoundError) as cm:
        self.platform.get_ui_element_rect(ui_selector)
      self.assertIn("Click me", str(cm.exception))

  def _create_platform_with_adb_path(
    self, adb_bin: pth.AnyPath
  ) -> AndroidAdbPlatform:
    self.host_platform.expect_sh(adb_bin, "start-server")
    devices_output = (
      "List of devices attached\n"
      f"{self.DEVICE_ID} device product:mock model:mock device:mock\n"
    )
    self.host_platform.expect_sh(
      adb_bin, "devices", "-l", result=devices_output
    )
    with mock.patch(
      "crossbench.plt.android_adb._find_adb_bin", return_value=adb_bin
    ):
      adb = Adb(self.host_platform, self.DEVICE_ID)
    return AndroidAdbPlatform(self.host_platform, self.DEVICE_ID, adb=adb)

  def test_uiautomator_device_path_and_teardown_cleanup(self) -> None:
    adb_bin = self.host_platform.path("/sdk/platform-tools/adb")
    adb_dir = str(adb_bin.parent)
    expected_path = f"{adb_dir}{self.host_platform.pathsep}/usr/bin"
    platform = self._create_platform_with_adb_path(adb_bin)

    observed_paths: list[str | None] = []
    mock_ad = mock.MagicMock()
    mock_ad.services.unregister_all.side_effect = lambda: observed_paths.append(
      os.environ.get("PATH")
    )

    with (
      mock.patch.dict(os.environ, {"PATH": "/usr/bin"}, clear=True),
      mock.patch(
        "crossbench.plt.android_adb._CrossbenchUiAutomatorDevice",
        return_value=mock_ad,
      ) as mock_device_cls,
      mock.patch("atexit.register") as mock_atexit_register,
      mock.patch("atexit.unregister") as mock_atexit_unregister,
    ):
      with platform.uiautomator_device(root_device=False) as ad:
        self.assertIs(ad, mock_ad)
        self.assertEqual(os.environ["PATH"], expected_path)

      self.assertEqual(os.environ["PATH"], "/usr/bin")
      mock_device_cls.assert_called_once_with(self.DEVICE_ID, root_device=False)
      mock_atexit_register.assert_called_once_with(
        platform._cleanup_uiautomator_device
      )
      mock_ad.services.unregister_all.assert_not_called()

      with platform.uiautomator_device(root_device=False) as ad_reused:
        self.assertIs(ad_reused, mock_ad)
        self.assertEqual(os.environ["PATH"], expected_path)
      mock_device_cls.assert_called_once()
      self.assertEqual(os.environ["PATH"], "/usr/bin")

      platform.teardown()
      self.assertEqual(observed_paths, [expected_path])
      self.assertEqual(os.environ["PATH"], "/usr/bin")
      mock_atexit_unregister.assert_called_once_with(
        platform._cleanup_uiautomator_device
      )

      # Subsequent teardown is a no-op.
      platform.teardown()
      self.assertEqual(mock_ad.services.unregister_all.call_count, 1)

  def test_uiautomator_device_atexit_cleanup_sets_adb_path(self) -> None:
    adb_bin = self.host_platform.path("/sdk/platform-tools/adb")
    adb_dir = str(adb_bin.parent)
    platform = self._create_platform_with_adb_path(adb_bin)

    observed_paths: list[str | None] = []
    mock_ad = mock.MagicMock()
    mock_ad.services.unregister_all.side_effect = lambda: observed_paths.append(
      os.environ.get("PATH")
    )

    with (
      mock.patch.dict(os.environ, {}, clear=True),
      mock.patch(
        "crossbench.plt.android_adb._CrossbenchUiAutomatorDevice",
        return_value=mock_ad,
      ),
      mock.patch("atexit.register") as mock_atexit_register,
      mock.patch("atexit.unregister") as mock_atexit_unregister,
    ):
      with platform.uiautomator_device(root_device=False):
        self.assertEqual(os.environ["PATH"], adb_dir)
      self.assertNotIn("PATH", os.environ)

      cleanup_cb = mock_atexit_register.call_args.args[0]
      cleanup_cb()
      self.assertEqual(observed_paths, [adb_dir])
      self.assertNotIn("PATH", os.environ)
      mock_atexit_unregister.assert_called_once_with(
        platform._cleanup_uiautomator_device
      )

  def test_uiautomator_device_reroot_and_register_error_cleanup(self) -> None:
    adb_bin = self.host_platform.path("/sdk/platform-tools/adb")
    adb_dir = str(adb_bin.parent)
    expected_path = f"{adb_dir}{self.host_platform.pathsep}/usr/bin"
    platform = self._create_platform_with_adb_path(adb_bin)

    observed_paths: list[str | None] = []
    first_ad = mock.MagicMock()
    first_ad.services.unregister_all.side_effect = lambda: (
      observed_paths.append(os.environ.get("PATH"))
    )
    second_ad = mock.MagicMock()
    second_ad.services.register.side_effect = RuntimeError("register failed")
    second_ad.services.unregister_all.side_effect = lambda: (
      observed_paths.append(os.environ.get("PATH"))
    )

    with (
      mock.patch.dict(os.environ, {"PATH": "/usr/bin"}, clear=True),
      mock.patch(
        "crossbench.plt.android_adb._CrossbenchUiAutomatorDevice",
        side_effect=[first_ad, second_ad],
      ),
      mock.patch("atexit.register"),
      mock.patch("atexit.unregister"),
    ):
      with platform.uiautomator_device(root_device=False) as ad:
        self.assertIs(ad, first_ad)
      self.assertEqual(os.environ["PATH"], "/usr/bin")

      with self.assertRaisesRegex(RuntimeError, "register failed"):
        with platform.uiautomator_device(root_device=True):
          pass

      self.assertEqual(observed_paths, [expected_path, expected_path])
      self.assertEqual(os.environ["PATH"], "/usr/bin")
      self.assertIsNone(platform._uiautomator_device_instance)

  def test_uiautomator_device_adb_in_path_edge_cases(self) -> None:
    # Bare adb binary name (no parent dir) leaves PATH untouched.
    bare_platform = self._create_platform_with_adb_path(
      self.host_platform.path("adb")
    )
    mock_ad = mock.MagicMock()
    with (
      mock.patch.dict(os.environ, {"PATH": "/usr/bin"}, clear=True),
      mock.patch(
        "crossbench.plt.android_adb._CrossbenchUiAutomatorDevice",
        return_value=mock_ad,
      ),
      mock.patch("atexit.register"),
      mock.patch("atexit.unregister"),
    ):
      with bare_platform.uiautomator_device(root_device=False):
        self.assertEqual(os.environ["PATH"], "/usr/bin")
      self.assertEqual(os.environ["PATH"], "/usr/bin")
      bare_platform.teardown()
      self.assertEqual(os.environ["PATH"], "/usr/bin")

    # Existing adb_dir in PATH is not duplicated or reordered.
    adb_bin = self.host_platform.path("/sdk/platform-tools/adb")
    adb_dir = str(adb_bin.parent)
    existing_path = f"/usr/bin{self.host_platform.pathsep}{adb_dir}"
    platform = self._create_platform_with_adb_path(adb_bin)
    with (
      mock.patch.dict(os.environ, {"PATH": existing_path}, clear=True),
      mock.patch(
        "crossbench.plt.android_adb._CrossbenchUiAutomatorDevice",
        return_value=mock_ad,
      ),
      mock.patch("atexit.register"),
      mock.patch("atexit.unregister"),
    ):
      with platform.uiautomator_device(root_device=False):
        self.assertEqual(os.environ["PATH"], existing_path)
      self.assertEqual(os.environ["PATH"], existing_path)
      platform.teardown()
      self.assertEqual(os.environ["PATH"], existing_path)

    # Empty PATH="" is restored to "" rather than deleted.
    empty_path_platform = self._create_platform_with_adb_path(adb_bin)
    with (
      mock.patch.dict(os.environ, {"PATH": ""}, clear=True),
      mock.patch(
        "crossbench.plt.android_adb._CrossbenchUiAutomatorDevice",
        return_value=mock_ad,
      ),
      mock.patch("atexit.register"),
      mock.patch("atexit.unregister"),
    ):
      with empty_path_platform.uiautomator_device(root_device=False):
        self.assertEqual(os.environ["PATH"], adb_dir)
      self.assertIn("PATH", os.environ)
      self.assertEqual(os.environ["PATH"], "")
      empty_path_platform.teardown()
      self.assertIn("PATH", os.environ)
      self.assertEqual(os.environ["PATH"], "")

  def test_dump_ui_tree_default(self) -> None:
    raw_xml = '<hierarchy rotation="0"><node text="Click me" /></hierarchy>'
    mock_ad = mock.MagicMock()
    mock_ad.ui.dump.return_value = raw_xml
    mock_context = mock.MagicMock()
    mock_context.__enter__.return_value = mock_ad
    mock_context.__exit__.return_value = None

    with mock.patch.object(
      self.platform, "uiautomator_device", return_value=mock_context
    ) as mock_uiautomator:
      result = self.platform.dump_ui_tree()

    mock_uiautomator.assert_called_once_with(root_device=False)
    mock_ad.ui.dump.assert_called_once_with(compressed=False, pretty=False)
    self.assertEqual(result, raw_xml)

  def test_dump_ui_tree_compressed(self) -> None:
    raw_xml = '<hierarchy rotation="0"><node text="Hi" /></hierarchy>'
    mock_ad = mock.MagicMock()
    mock_ad.ui.dump.return_value = raw_xml
    mock_context = mock.MagicMock()
    mock_context.__enter__.return_value = mock_ad
    mock_context.__exit__.return_value = None

    with mock.patch.object(
      self.platform, "uiautomator_device", return_value=mock_context
    ) as mock_uiautomator:
      result = self.platform.dump_ui_tree(compressed=True)

    mock_uiautomator.assert_called_once_with(root_device=False)
    mock_ad.ui.dump.assert_called_once_with(compressed=True, pretty=False)
    self.assertEqual(result, raw_xml)

  def test_root_usb_and_noop_when_already_root(self) -> None:
    self.expect_sh("id", result="uid=0(root) gid=0(root)")
    self.adb.root()

    self.expect_sh("id", result="uid=2000(shell) gid=2000(shell)")
    self.expect_adb("root")
    self.expect_adb("wait-for-device")
    self.adb.root()

  def test_unroot_usb_and_noop_when_not_root(self) -> None:
    self.expect_sh("id", result="uid=2000(shell) gid=2000(shell)")
    self.adb.unroot()

    self.expect_sh("id", result="uid=0(root) gid=0(root)")
    self.expect_adb("unroot")
    self.expect_adb("wait-for-device")
    self.adb.unroot()

  def test_is_tcp_endpoint(self) -> None:
    self.assertTrue(is_adb_tcp_endpoint("192.168.0.5:5555"))
    self.assertTrue(is_adb_tcp_endpoint("satlab-dut-host1:5555"))
    self.assertTrue(is_adb_tcp_endpoint("[::1]:5555"))
    self.assertFalse(is_adb_tcp_endpoint(None))
    self.assertFalse(is_adb_tcp_endpoint(""))
    self.assertFalse(is_adb_tcp_endpoint(":"))
    self.assertFalse(is_adb_tcp_endpoint(":5555"))
    self.assertFalse(is_adb_tcp_endpoint("0a388e93"))
    self.assertFalse(is_adb_tcp_endpoint("model:Nexus_7"))
    self.assertFalse(is_adb_tcp_endpoint("transport_id:3"))
    self.assertFalse(is_adb_tcp_endpoint("192.168.0.5:0"))
    self.assertFalse(is_adb_tcp_endpoint("192.168.0.5:70000"))
    self.assertFalse(is_adb_tcp_endpoint("http://192.168.0.5:5555"))
    self.assertFalse(is_adb_tcp_endpoint("192.168.0.5:5555/path"))
    self.assertFalse(is_adb_tcp_endpoint("@192.168.0.5:5555"))
    self.assertFalse(is_adb_tcp_endpoint("foo bar:5555"))

  def test_adb_devices_skips_offline_entries(self) -> None:
    raw = (
      "List of devices attached\n"
      "192.168.0.5:5555 offline transport_id:4\n"
      "0a388e93 device usb:1-1 product:razor model:Nexus_7 device:flo\n"
    )
    self.host_platform.expect_sh(
      pathlib.Path("adb"), "devices", "-l", result=raw
    )
    devices = adb_devices(self.host_platform)
    self.assertEqual(list(devices.keys()), ["0a388e93"])

  def test_adb_connect_invalid_args(self) -> None:
    with self.assertRaises(ValueError):
      adb_connect(self.host_platform, "")

  def test_adb_connect_timeout(self) -> None:
    with (
      mock.patch.object(
        WaitRange,
        "wait_with_backoff",
        side_effect=TimeoutError("timeout"),
      ),
      self.assertRaises(TimeoutError),
    ):
      adb_connect(self.host_platform, "192.168.0.5:5555")

  def test_adb_connect_retries_offline_then_succeeds(self) -> None:
    serial = "192.168.0.5:5555"
    offline_out = f"List of devices attached\n{serial} offline transport_id:4\n"
    online_out = (
      "List of devices attached\n"
      f"{serial} device product:brya model:mica device:mica\n"
    )
    self.host_platform.expect_sh(pathlib.Path("adb"), "connect", serial)
    self.host_platform.expect_sh(
      pathlib.Path("adb"), "devices", "-l", result=offline_out
    )
    self.host_platform.expect_sh(pathlib.Path("adb"), "disconnect", serial)
    self.host_platform.expect_sh(pathlib.Path("adb"), "connect", serial)
    self.host_platform.expect_sh(
      pathlib.Path("adb"), "devices", "-l", result=online_out
    )
    devices = adb_connect(self.host_platform, serial)
    self.assertIn(serial, devices)

  def test_create_tcp_device_auto_connects(self) -> None:
    serial = "satlab-dut1:5555"
    empty_out = "List of devices attached\n"
    online_out = (
      "List of devices attached\n"
      f"{serial} device product:brya model:mica device:mica\n"
    )
    self.expect_startup_devices(empty_out)
    self.host_platform.expect_sh(pathlib.Path("adb"), "connect", serial)
    self.host_platform.expect_sh(
      pathlib.Path("adb"), "devices", "-l", result=online_out
    )
    adb = Adb(self.host_platform, serial)
    self.assertEqual(adb.serial_id, serial)

  def test_root_tcp_reconnects(self) -> None:
    serial = "satlab-dut1:5555"
    online_out = (
      "List of devices attached\n"
      f"{serial} device product:brya model:mica device:mica\n"
    )
    self.expect_startup_devices(online_out)
    adb = Adb(self.host_platform, serial)
    self.host_platform.expect_sh(
      pathlib.Path("adb"),
      "-s",
      serial,
      "shell",
      "id",
      result="uid=2000(shell)",
    )
    self.host_platform.expect_sh(pathlib.Path("adb"), "-s", serial, "root")
    self.host_platform.expect_sh(pathlib.Path("adb"), "connect", serial)
    self.host_platform.expect_sh(
      pathlib.Path("adb"), "devices", "-l", result=online_out
    )
    adb.root()

  def test_setup_hsum_switches_user_timeout(self) -> None:
    self.expect_sh("am get-current-user", result="0\n")
    self.expect_sh("getprop ro.build.version.sdk", result="36")
    self.expect_sh("cmd user is-headless-system-user-mode", result="true\n")
    self.expect_sh(
      "cmd user list -v",
      result=(
        "0: id=0, name=System, type=system.HEADLESS\n"
        "1: id=10, name=Owner, type=full.MAIN\n"
      ),
    )
    self.expect_sh("am switch-user 10")
    with (
      mock.patch.object(
        WaitRange, "wait_with_backoff", side_effect=TimeoutError("timeout")
      ),
      self.assertRaisesRegex(
        TimeoutError, "Timed out waiting for foreground user 10"
      ),
    ):
      self.platform.setup()

  def test_setup_hsum_switches_user(self) -> None:
    self.expect_sh("am get-current-user", result="0\n")
    self.expect_sh("getprop ro.build.version.sdk", result="36")
    self.expect_sh("cmd user is-headless-system-user-mode", result="true\n")
    self.expect_sh(
      "cmd user list -v",
      result=(
        "0: id=0, name=System, type=system.HEADLESS\n"
        "1: id=10, name=Owner, type=full.MAIN\n"
      ),
    )
    self.expect_sh("am switch-user 10")
    self.expect_sh("am get-current-user", result="0\n")
    self.expect_sh("am get-current-user", result="10\n")
    self.expect_sh("settings get global device_provisioned", result="1\n")
    with mock.patch.object(self.platform, "sleep"):
      self.platform.setup()

  def test_setup_unprovisioned_dismisses_oobe(self) -> None:
    self.expect_sh("am get-current-user", result="10\n")
    self.expect_sh("settings get global device_provisioned", result="0\n")
    self.expect_sh("id", result="uid=2000(shell) gid=2000(shell)")
    self.expect_sh("su 0 id", result="uid=0(root) gid=0(root)")
    self.expect_sh("su 0 am start -a com.android.setupwizard.FOUR_CORNER_EXIT")
    self.expect_sh("settings get global device_provisioned", result="1\n")
    with mock.patch.object(self.platform, "sleep"):
      self.platform.setup()

  def test_cpu_temperature_with_su(self) -> None:
    self.expect_sh("id", result="uid=2000(shell) gid=2000(shell)")
    self.expect_sh("su 0 id", result="uid=0(root) gid=0(root)")
    self.expect_sh("su 0 ls -1 /sys/class/thermal", result="thermal_zone0\n")
    self.expect_sh(
      "su 0 cat /sys/class/thermal/thermal_zone0/mode", result="enabled\n"
    )
    self.expect_sh(
      "su 0 cat /sys/class/thermal/thermal_zone0/type",
      result="x86_pkg_temp\n",
    )
    self.expect_sh(
      "su 0 cat /sys/class/thermal/thermal_zone0/temp", result="39000\n"
    )
    self.expect_sh(
      "su 0 cat /sys/class/thermal/thermal_zone0/temp", result="39500\n"
    )
    temp_c = self.platform.cpu_temperature()
    assert temp_c is not None
    self.assertAlmostEqual(temp_c, 39.5)

  def test_cpu_temperature_unreadable_thermal_dir_returns_none(self) -> None:
    self.expect_sh("id", result="uid=2000(shell) gid=2000(shell)")
    self.expect_sh("su 0 id", result="")
    self.expect_path_check("-d", "/sys/class/thermal", exists=True)
    with mock.patch.object(
      self.platform,
      "iterdir",
      side_effect=OSError("Permission denied"),
    ):
      self.assertIsNone(self.platform.cpu_temperature())

  def test_cpu_ticks_with_su(self) -> None:
    self.expect_sh("id", result="uid=2000(shell) gid=2000(shell)")
    self.expect_sh("su 0 id", result="uid=0(root) gid=0(root)")
    self.expect_sh(
      "su 0 cat /proc/stat",
      result="cpu  100 20 30 800 50 5 10 15 7 3\n",
    )
    ticks = self.platform.cpu_ticks()
    assert ticks is not None
    self.assertEqual((ticks.busy, ticks.total), (180, 1030))

  def test_cpu_ticks_unreadable_returns_none(self) -> None:
    self.expect_sh("id", result="uid=2000(shell) gid=2000(shell)")
    self.expect_sh("su 0 id", result="")
    with mock.patch.object(
      self.platform, "cat", side_effect=OSError("Permission denied")
    ):
      self.assertIsNone(self.platform.cpu_ticks())

  def test_disk_io_operations_with_su(self) -> None:
    self.expect_sh("id", result="uid=2000(shell) gid=2000(shell)")
    self.expect_sh("su 0 id", result="uid=0(root) gid=0(root)")
    self.expect_sh(
      "su 0 cat /proc/diskstats",
      result=(
        " 259       0 nvme0n1 100 0 800 10 200 0 1600 20 0 5 30\n"
        " 259       1 nvme0n1p1 90 0 700 9 190 0 1500 19 0 5 28\n"
      ),
    )
    self.assertEqual(self.platform.disk_io_operations(), 300)

  def test_disk_io_operations_unreadable_returns_none(self) -> None:
    self.expect_sh("id", result="uid=2000(shell) gid=2000(shell)")
    self.expect_sh("su 0 id", result="")
    with mock.patch.object(
      self.platform, "cat", side_effect=OSError("Permission denied")
    ):
      self.assertIsNone(self.platform.disk_io_operations())

  def test_max_fan_speed_with_su(self) -> None:
    self.expect_sh("getprop ro.build.characteristics", result="desktop\n")
    self.expect_sh("which ectool", result="/system/bin/ectool\n")
    self.expect_path_check("-e", "/system/bin/ectool", exists=True)
    self.expect_sh("id", result="uid=2000(shell) gid=2000(shell)")
    self.expect_sh("su 0 id", result="uid=0(root) gid=0(root)")
    self.expect_sh(
      "su 0 /system/bin/ectool pwmgetnumfans", result="Number of fans = 1\n"
    )
    self.expect_sh("su 0 /system/bin/ectool fanduty 100 --idx 0")
    self.expect_sh("su 0 /system/bin/ectool autofanctrl")
    self.assertTrue(self.platform.supports_fan_control)
    with self.platform.max_fan_speed() as pulse_fan:
      pulse_fan()

  def test_max_fan_speed_non_desktop_noop(self) -> None:
    self.expect_sh("getprop ro.build.characteristics", result="default\n")
    self.assertFalse(self.platform.supports_fan_control)
    with self.platform.max_fan_speed() as pulse_fan:
      pulse_fan()

  def test_setup_unprovisioned_dismisses_oobe_timeout(self) -> None:
    self.expect_sh("am get-current-user", result="10\n")
    self.expect_sh("settings get global device_provisioned", result="0\n")
    self.expect_sh("id", result="uid=2000(shell) gid=2000(shell)")
    self.expect_sh("su 0 id", result="uid=0(root) gid=0(root)")
    self.expect_sh("su 0 am start -a com.android.setupwizard.FOUR_CORNER_EXIT")
    with (
      mock.patch.object(
        WaitRange, "wait_with_backoff", side_effect=TimeoutError("timeout")
      ),
      self.assertRaisesRegex(
        TimeoutError, "Timed out waiting for SetupWizard OOBE dismissal"
      ),
    ):
      self.platform.setup()

  def test_setup_skips_oobe_bypass_when_disabled(self) -> None:
    platform = AndroidAdbPlatform(
      self.host_platform, self.DEVICE_ID, adb=self.adb, bypass_oobe=False
    )
    self.assertFalse(platform.bypass_oobe)
    self.expect_sh("am get-current-user", result="10\n")
    platform.setup()

  def _create_axml(self, package_name: str) -> bytes:
    # A very minimal Android Binary XML generator for testing.
    # 1. String Pool
    strings = ["manifest", "package", package_name]
    str_offsets = []
    pool_data = b""
    for s in strings:
      str_offsets.append(len(pool_data))
      encoded = s.encode("utf-16le")
      pool_data += struct.pack("<H", len(s)) + encoded + b"\x00\x00"

    # Pad pool_data to 4 bytes
    if len(pool_data) % 4:
      pool_data += b"\x00" * (4 - len(pool_data) % 4)

    header_size = 28
    chunk_size = header_size + len(strings) * 4 + len(pool_data)
    style_count = 0
    flags = 0
    string_offset = header_size + len(strings) * 4
    style_offset = 0

    string_pool_chunk = struct.pack(
      "<HHL LLLLL",
      RES_STRING_POOL_TYPE,
      header_size,
      chunk_size,
      len(strings),
      style_count,
      flags,
      string_offset,
      style_offset,
    )
    for offset in str_offsets:
      string_pool_chunk += struct.pack("<L", offset)
    string_pool_chunk += pool_data

    # 2. Manifest Start Element
    # RES_XML_START_ELEMENT_TYPE, Header=16, Ext=20
    attr_ns = 0xFFFFFFFF
    attr_name = 1  # "package" index in string pool
    attr_raw = 2  # package_name index in string pool
    attr_type = 0
    attr_data = 2  # package_name index in string pool
    attr_data_bytes = struct.pack(
      "<LLLLL", attr_ns, attr_name, attr_raw, attr_type, attr_data
    )

    element_header_size = 16
    element_ext_size = 20
    element_chunk_size = (
      element_header_size + element_ext_size + len(attr_data_bytes)
    )

    line_number = 0
    comment_idx = 0xFFFFFFFF
    ns_idx = 0xFFFFFFFF
    name_idx = 0  # "manifest" index in string pool
    attr_start = element_ext_size
    attr_size = 20
    attr_count = 1
    id_idx = 0
    class_idx = 0
    style_idx = 0

    start_element_chunk = struct.pack(
      "<HHL LLLL HH HHHH",
      RES_XML_START_ELEMENT_TYPE,
      element_header_size,
      element_chunk_size,
      line_number,
      comment_idx,
      ns_idx,
      name_idx,
      attr_start,
      attr_size,
      attr_count,
      id_idx,
      class_idx,
      style_idx,
    )
    start_element_chunk += attr_data_bytes

    axml_header = struct.pack(
      "<HHL",
      RES_XML_TYPE,
      0x0008,
      8 + len(string_pool_chunk) + len(start_element_chunk),
    )
    return axml_header + string_pool_chunk + start_element_chunk


class AndroidBuildTypeTestCase(unittest.TestCase):
  def test_parse_set_wildcard(self) -> None:
    self.assertIsNone(AndroidBuildType.parse_set("*"))

  def test_parse_set_single(self) -> None:
    self.assertEqual(
      AndroidBuildType.parse_set("user"), frozenset({AndroidBuildType.USER})
    )
    self.assertEqual(
      AndroidBuildType.parse_set("USERDEBUG"),
      frozenset({AndroidBuildType.USERDEBUG}),
    )

  def test_parse_set_list(self) -> None:
    self.assertEqual(
      AndroidBuildType.parse_set("user, eng,user"),
      frozenset({AndroidBuildType.USER, AndroidBuildType.ENG}),
    )

  def test_parse_set_invalid(self) -> None:
    with self.assertRaisesRegex(argparse.ArgumentTypeError, "debug"):
      AndroidBuildType.parse_set("user,debug")
    with self.assertRaises(argparse.ArgumentTypeError):
      AndroidBuildType.parse_set("")
    with self.assertRaises(argparse.ArgumentTypeError):
      AndroidBuildType.parse_set("*,user")


if __name__ == "__main__":
  test_helper.run_pytest(__file__)

# Copyright 2023 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import abc
import argparse
import datetime as dt
import pathlib
from typing import Final, override
from unittest import mock

import crossbench.path as pth
from crossbench import plt
from crossbench.plt.posix import PosixPlatform
from tests.crossbench.base import CrossbenchFakeFsTestCase
from tests.crossbench.mock_helper import MockPlatform, MockPlatformMixin

GCS_URL: Final[str] = (
  "gs://chrome-partner-loadline/archive_phone_20260331.wprgo"
)
GCS_FILE_SIZE: Final[int] = 45678


class FakeGcsBlob:
  """Minimal stand-in for google.cloud.storage.blob.Blob."""

  def __init__(
    self,
    size: int,
    download_size: int,
    download_error: BaseException | None = None,
  ) -> None:
    # Size reported by the object metadata.
    self.size: int = size
    # Number of bytes written by a download.
    self.download_size: int = download_size
    # Raised by a download after writing download_size bytes.
    self.download_error: BaseException | None = download_error

  def reload(self) -> None:
    pass

  def download_to_filename(self, filename: str) -> None:
    pathlib.Path(filename).write_bytes(b"\0" * self.download_size)
    if self.download_error:
      raise self.download_error


class BaseMockPlatformTestCase(CrossbenchFakeFsTestCase, metaclass=abc.ABCMeta):
  __test__ = False

  @override
  def setUp(self) -> None:
    super().setUp()
    self.host_platform: MockPlatform = self.setup_host_platform()
    self.platform: plt.Platform = self.setup_platform()

  def setup_host_platform(self) -> MockPlatform:
    return MockPlatform()

  def setup_platform(self) -> plt.Platform:
    return self.host_platform

  def mock_platform_str(self, platform, name) -> None:
    # Mock out str(platform) to avoid secondary errors when printing the
    # platform name in failing tests.
    patcher = mock.patch.object(type(platform), "__str__", return_value=name)
    self.addCleanup(patcher.stop)
    patcher.start()

  def tearDown(self):
    expected_sh_cmds = self.host_platform.expected_sh_cmds
    if expected_sh_cmds is not None:
      self.assertSequenceEqual(
        expected_sh_cmds, [], "Got additional unused shell cmds."
      )
    self.assertTrue(self.platform.ports.is_empty)
    super().tearDown()

  def expect_sh(self, *args, result="", returncode: int = 0):
    self.assertIsInstance(self.platform, MockPlatformMixin)
    self.platform.expect_sh(*args, result=result, returncode=returncode)

  def test_is_android(self):
    self.assertFalse(self.platform.is_android)

  def test_is_macos(self):
    self.assertFalse(self.platform.is_macos)

  def test_is_ios(self):
    self.assertFalse(self.platform.is_ios)

  def test_is_linux(self):
    self.assertFalse(self.platform.is_linux)

  def test_is_win(self):
    self.assertFalse(self.platform.is_win)

  def test_is_posix(self):
    self.assertFalse(self.platform.is_posix)

  def test_is_remote_ssh(self):
    self.assertFalse(self.platform.is_remote_ssh)

  def test_is_chromeos(self):
    self.assertFalse(self.platform.is_chromeos)

  def test_is_pyodide(self):
    self.assertFalse(self.platform.is_pyodide)

  def test_is_desktop(self) -> None:
    self.assertEqual(
      self.platform.is_desktop,
      not (self.platform.is_android or self.platform.is_ios),
    )

  def test_landscape_device_config(self) -> None:
    self.assertIsNone(self.platform.landscape_device_config())

  def test_get_active_tasks(self) -> None:
    self.assertEqual(self.platform.get_active_tasks(), [])

  def test_set_screen_rotation_not_implemented(self) -> None:
    if self.platform.is_android:
      return
    with self.assertRaisesRegex(
      NotImplementedError, "'set_screen_rotation' is not supported"
    ):
      self.platform.set_screen_rotation(90)

  def test_launch_app_not_implemented(self) -> None:
    if self.platform.is_android or self.platform.is_ios:
      return
    with self.assertRaisesRegex(
      NotImplementedError, "'launch_app' is not supported"
    ):
      self.platform.launch_app("com.example/.Main", url="https://example.com")
  def test_screenshot_bytes(self) -> None:
    if not self.platform.is_local:
      return
    expected = b"\x89PNG\r\n\x1a\n"
    with mock.patch.object(
      self.platform,
      "screenshot",
      side_effect=lambda path: self.platform.write_bytes(path, expected),
    ):
      self.assertEqual(self.platform.screenshot_bytes(), expected)

  def test_setup(self) -> None:
    self.platform.setup()

  def test_pathsep(self):
    expected = ";" if self.platform.is_win else ":"
    self.assertEqual(self.platform.pathsep, expected)

  def test_join_path_list(self):
    self.assertEqual(self.platform.join_path_list(""), "")
    self.assertEqual(self.platform.join_path_list([]), "")
    p1 = self.platform.path("foo/bar")
    p2 = self.platform.path("baz/qux")
    self.assertEqual(self.platform.join_path_list(p1), str(p1))
    self.assertEqual(
      self.platform.join_path_list([p1, p2]), f"{p1}{self.platform.pathsep}{p2}"
    )
    self.assertEqual(
      self.platform.join_path_list([p1, "", p2]),
      f"{p1}{self.platform.pathsep}{p2}",
    )

  def test_split_path_list(self):
    self.assertEqual(self.platform.split_path_list(""), ())
    p1 = self.platform.path("foo/bar")
    p2 = self.platform.path("baz/qux")
    path_str = f"{p1}{self.platform.pathsep}{p2}"
    self.assertEqual(self.platform.split_path_list(path_str), (p1, p2))

  def test_port_forward_invalid(self):
    with self.platform.ports.nested() as ports:
      with self.assertRaisesRegex(argparse.ArgumentTypeError, "local_port"):
        ports.forward(-1, -1)

  def test_reverse_port_forward_invalid(self):
    with self.platform.ports.nested() as ports:
      with self.assertRaisesRegex(argparse.ArgumentTypeError, "remote_port"):
        ports.reverse_forward(-1, -1)

  def test_is_remote_desktop_no_script(self):
    if not self.platform.is_local and self.platform.is_linux:
      self.expect_sh(
        "'[' -e /opt/google/chrome-remote-desktop/is-remoting-session ']'",
        returncode=1,
      )
    self.assertFalse(self.platform.is_remote_desktop)

  def test_open_url(self):
    if not self.platform.is_local:
      with self.assertRaises(RuntimeError):
        self.platform.open_url("https://example.com")
      return
    with mock.patch("webbrowser.open") as mock_open:
      mock_open.return_value = True
      self.assertTrue(self.platform.open_url("https://example.com"))
      mock_open.assert_called_once_with("https://example.com")

  def test_open_url_invalid(self):
    if not self.platform.is_local:
      with self.assertRaises(RuntimeError):
        self.platform.open_url("ftp://example.com")
      return
    with self.assertRaises(argparse.ArgumentTypeError):
      self.platform.open_url("ftp://example.com")
    with self.assertRaises(argparse.ArgumentTypeError):
      self.platform.open_url("not-a-url")

  def _gcs_download_dest(self) -> pth.LocalPath:
    # GCS downloads always land on the host, even for remote platforms.
    return self.host_platform.local_path("/cache/wpr/archive.wprgo")

  def _download_gcs_file(self, blob: FakeGcsBlob, dest: pth.LocalPath) -> None:
    with mock.patch.object(self.platform, "get_gcs_blob", return_value=blob):
      self.platform.download_gcs_file(GCS_URL, dest)

  def test_download_gcs_file(self) -> None:
    dest = self._gcs_download_dest()
    self._download_gcs_file(FakeGcsBlob(GCS_FILE_SIZE, GCS_FILE_SIZE), dest)
    self.assertEqual(dest.stat().st_size, GCS_FILE_SIZE)

  def _assert_gcs_nothing_cached(self, dest: pth.LocalPath) -> None:
    # Nothing is cached, so the next run downloads the file again.
    self.assertFalse(dest.exists())
    self.assertEqual([], list(dest.parent.iterdir()))

  def test_download_gcs_file_failure_is_not_kept(self) -> None:
    dest = self._gcs_download_dest()
    for error in (OSError("Connection reset"), KeyboardInterrupt()):
      with self.subTest(error=type(error).__name__):
        # Downloads that fail halfway still leave bytes on disk.
        blob = FakeGcsBlob(GCS_FILE_SIZE, GCS_FILE_SIZE // 2, error)
        with self.assertRaises(type(error)):
          self._download_gcs_file(blob, dest)
        self._assert_gcs_nothing_cached(dest)

  def test_download_gcs_file_size_mismatch_is_rejected(self) -> None:
    dest = self._gcs_download_dest()
    for download_size in (0, GCS_FILE_SIZE - 1, GCS_FILE_SIZE + 1):
      with self.subTest(download_size=download_size):
        with self.assertRaisesRegex(OSError, "Size mismatch"):
          self._download_gcs_file(
            FakeGcsBlob(GCS_FILE_SIZE, download_size), dest
          )
        self._assert_gcs_nothing_cached(dest)


class BaseLocalMockPlatformTestMixin(BaseMockPlatformTestCase):
  def test_local_port_forward_invalid(self):
    with self.platform.ports.nested() as ports:
      with self.assertRaisesRegex(ValueError, "local platform"):
        ports.forward(1000, 2000)

  def test_local_reverse_port_forward_invalid(self):
    with self.platform.ports.nested() as ports:
      with self.assertRaisesRegex(ValueError, "local platform"):
        ports.reverse_forward(1000, 2000)

  def test_local_reverse_port_forward(self):
    with self.platform.ports.nested() as ports:
      port = self.platform.get_free_port()
      self.assertEqual(ports.reverse_forward(port, port), port)
      ports.stop_reverse_forward(port)

  def test_local_port_forward(self):
    with self.platform.ports.nested() as ports:
      port = self.platform.get_free_port()
      self.assertEqual(ports.forward(port, port), port)
      ports.stop_forward(port)

  def test_copy_dir_options(self) -> None:
    src_dir = self.platform.local_path(pth.LocalPath("/copy_dir_src"))
    dst_dir = self.platform.local_path(pth.LocalPath("/copy_dir_dst"))
    self.fs.create_file(src_dir / "keep.txt", contents="hello")
    self.fs.create_file(src_dir / "skip.tmp", contents="ignored")
    self.fs.create_symlink(src_dir / "link.txt", src_dir / "keep.txt")
    self.fs.create_symlink(src_dir / "dangling", src_dir / "missing")
    self.fs.create_dir(dst_dir)
    # pyfakefs raises AttributeError on os.listxattr when emulating non-Linux
    # OSes on a Linux host.
    with mock.patch("os.listxattr", return_value=[], create=True):
      self.platform.copy_dir(
        src_dir,
        dst_dir,
        symlinks=True,
        ignore_patterns=("*.tmp",),
        ignore_dangling_symlinks=True,
        dirs_exist_ok=True,
      )
    self.assertEqual((dst_dir / "keep.txt").read_text(), "hello")
    self.assertFalse((dst_dir / "skip.tmp").exists())
    dst_link = dst_dir / "link.txt"
    dst_dangling = dst_dir / "dangling"
    if self.platform.is_win:
      self.assertFalse(dst_link.is_symlink())
      self.assertEqual(dst_link.read_text(), "hello")
      self.assertFalse(dst_dangling.exists() or dst_dangling.is_symlink())
    else:
      self.assertTrue(dst_link.is_symlink())
      self.assertTrue(dst_dangling.is_symlink())

  def test_primary_interface_ip_mock_default(self) -> None:
    self.assertEqual(self.platform.primary_interface_ip(), "192.0.2.1")

  def test_primary_interface_ip_returns_usable_route_ipv4(self) -> None:
    with mock.patch.object(
      self.platform, "_probe_route_ipv4", return_value="192.168.1.42"
    ):
      resolved = plt.Platform.primary_interface_ip(self.platform)

    self.assertEqual(resolved, "192.168.1.42")

  def test_primary_interface_ip_raises_for_unusable_route_ipv4(self) -> None:
    unusable = ("", "127.0.0.1", "0.0.0.0", "169.254.10.20", "224.0.0.1", "bad")
    for candidate in unusable:
      with mock.patch.object(
        self.platform, "_probe_route_ipv4", return_value=candidate
      ):
        with self.assertRaisesRegex(RuntimeError, "non-loopback IPv4"):
          plt.Platform.primary_interface_ip(self.platform)


class BasePosixMockPlatformTestCase(BaseMockPlatformTestCase):
  platform: PosixPlatform

  @override
  def tearDown(self) -> None:
    assert isinstance(self.platform, PosixPlatform)
    super().tearDown()

  def test_is_posix(self):
    self.assertTrue(self.platform.is_posix)

  def test_remote_copy_dir_options_unsupported(self) -> None:
    if self.platform.is_local:
      return
    src_dir = pth.AnyPosixPath("/src")
    dst_dir = pth.AnyPosixPath("/dst")
    with self.assertRaises(NotImplementedError):
      self.platform.copy_dir(src_dir, dst_dir, dirs_exist_ok=True)
    with self.assertRaises(NotImplementedError):
      self.platform.copy_dir(src_dir, dst_dir, ignore_patterns=("*.tmp",))
    with self.assertRaises(NotImplementedError):
      self.platform.copy_dir(src_dir, dst_dir, symlinks=True)
    with self.assertRaises(NotImplementedError):
      self.platform.copy_dir(src_dir, dst_dir, ignore_dangling_symlinks=True)

  def test_path_conversion(self):
    self.assertIsInstance(self.platform.path("foo/bar"), pathlib.PurePosixPath)
    self.assertIsInstance(
      self.platform.path(pathlib.PurePath("foo/bar")), pathlib.PurePosixPath
    )
    self.assertIsInstance(
      self.platform.path(pathlib.PureWindowsPath("foo/bar")),
      pathlib.PurePosixPath,
    )
    self.assertIsInstance(
      self.platform.path(pathlib.PurePosixPath("foo/bar")),
      pathlib.PurePosixPath,
    )

  def test_win_absolute_path_conversion(self):
    if not plt.PLATFORM.is_win:
      return
    windows_path = pth.AnyWindowsPath("/foo/bar/file")
    abs_path = self.platform.absolute(windows_path)
    self.assertEqual(str(abs_path), "/foo/bar/file")
    self.assertIsInstance(abs_path, pth.AnyPosixPath)
    self.assertTrue(abs_path.is_absolute())
    self.assertTrue(self.platform.is_absolute(abs_path))

  def test_win_absolute_path_conversion_drive(self):
    if not plt.PLATFORM.is_win:
      return
    windows_path = pth.AnyWindowsPath("C:/foo/bar/file")
    abs_path = self.platform.absolute(windows_path)
    self.assertEqual(str(abs_path), "/foo/bar/file")
    self.assertIsInstance(abs_path, pth.AnyPosixPath)
    self.assertTrue(abs_path.is_absolute())
    self.assertTrue(self.platform.is_absolute(abs_path))

  def test_uptime(self):
    self.expect_sh(
      "uptime",
      result="12:25  up  3:26, 2 users, load averages: 4.27 4.29 4.80\n",
    )
    uptime = self.platform.uptime()
    self.assertEqual(uptime, dt.timedelta(hours=3, minutes=26))
    self.expect_sh(
      "uptime",
      result=(
        "12:54:27 up 5 days,  2:48,  3 users,  load average: 1.62, 2.15, 2.07\n"
      ),
    )
    uptime = self.platform.uptime()
    self.assertEqual(uptime, dt.timedelta(days=5, hours=2, minutes=48))
    self.expect_sh(
      "uptime",
      result="12:25  up 3 hrs, 2 users, load averages: 4.27 4.29 4.80\n",
    )
    uptime = self.platform.uptime()
    self.assertEqual(uptime, dt.timedelta(hours=3))
    self.expect_sh(
      "uptime",
      result="12:25  up 5 days, 1 hr, 2 users, load averages: 4.27 4.29\n",
    )
    uptime = self.platform.uptime()
    self.assertEqual(uptime, dt.timedelta(days=5, hours=1))
    self.expect_sh(
      "uptime",
      result="12:25  up 45 secs, 2 users, load averages: 4.27 4.29 4.80\n",
    )
    uptime = self.platform.uptime()
    self.assertEqual(uptime, dt.timedelta(seconds=45))


class PlatformClipboardTestCase(
  CrossbenchFakeFsTestCase, metaclass=abc.ABCMeta
):
  __test__ = False

  @abc.abstractmethod
  def create_platform(self) -> plt.Platform:
    pass

  @abc.abstractmethod
  def clipboard_tool_configs(
    self,
  ) -> list[tuple[str, pth.LocalPath, list[str]]]:
    pass

  def test_clipboard_not_found(self) -> None:
    platform = self.create_platform()
    self.assertFalse(platform.has_clipboard)
    with self.assertRaises(AssertionError):
      platform.set_clipboard("test")

  def test_set_clipboard(self) -> None:
    for tool_name, bin_path, extra_args in self.clipboard_tool_configs():
      with self.subTest(tool=tool_name):
        platform = self.create_platform()
        with mock.patch.object(platform, "which") as mock_which:
          # mock_which.side_effect handles calls to platform.which(name)
          # and returns bin_path only if name matches tool_name,
          # otherwise returning None.
          mock_which.side_effect = {tool_name: bin_path}.get
          self._test_set_clipboard(platform, bin_path, extra_args)

  def _test_set_clipboard(
    self,
    platform: plt.Platform,
    bin_path: pth.LocalPath,
    extra_args: list[str],
  ) -> None:
    self.assertTrue(platform.has_clipboard)
    with mock.patch.object(platform, "sh") as mock_sh:
      platform.set_clipboard("hello")

      mock_sh.assert_called_once_with(
        bin_path,
        *extra_args,
        input=b"hello",
        check=True,
      )

# Copyright 2023 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import contextlib
import datetime as dt
import functools
import logging
import os
import shutil
from typing import TYPE_CHECKING, Final, Iterable, Sequence, override

if TYPE_CHECKING:
  from crossbench.action_runner.input_events import InputEvent
  from crossbench.action_runner.virtual_device.virtual_device_config import (
    VirtualDeviceConfig,
  )
  from crossbench.plt.display_info import DisplayResolution
  from crossbench.plt.types import TupleCmdArgs

import psutil

from crossbench import path as pth
from crossbench.helper.size import Size
from crossbench.helper.wait import WaitRange
from crossbench.plt.base import Platform
from crossbench.plt.bin import WIN_BINARY_SUFFIXES, Binaries
from crossbench.plt.process_meminfo import ProcessMeminfo
from crossbench.plt.signals import WinSignals
from crossbench.plt.version import PlatformVersion
from crossbench.plt.win_input import (
  CtypesWin32InputApi,
  Win32InputApi,
  WinInputInjector,
)
from crossbench.plt.win_screenshot import (
  CtypesWin32ScreenCaptureApi,
  Win32ScreenCaptureApi,
  WinScreenCapture,
)


class WinVersion(PlatformVersion):
  pass


class WinPlatform(Platform):
  # Transient Windows error codes when a recently exited subprocess (e.g.
  # Chrome's on_device_model utility process releasing mmap'd model files) is
  # still closing file handles during teardown:
  #   5   = ERROR_ACCESS_DENIED (delete-pending / handle still closing)
  #   32  = ERROR_SHARING_VIOLATION (file in use by another process)
  #   145 = ERROR_DIR_NOT_EMPTY (delete-pending child file)
  _TRANSIENT_RM_WINERRORS: Final[frozenset[int]] = frozenset({5, 32, 145})
  _RM_RETRY_WAIT_RANGE: Final[WaitRange] = WaitRange(
    min=0.1,
    max=4.0,
    factor=2.0,
    max_iterations=7,
  )

  # TODO: support remote platforms
  SEARCH_PATHS = (
    pth.LocalPath("."),
    pth.LocalPath(os.path.expandvars("%ProgramFiles%")),
    pth.LocalPath(os.path.expandvars("%ProgramFiles(x86)%")),
    pth.LocalPath(os.path.expandvars("%APPDATA%")),
    pth.LocalPath(os.path.expandvars("%LOCALAPPDATA%")),
  )

  def __init__(self) -> None:
    super().__init__()
    # Lazily created on first use, see _input_injector().
    self._win_input_injector: WinInputInjector | None = None

  @property
  def signals(self) -> type[WinSignals]:
    return WinSignals

  @property
  @override
  def is_win(self) -> bool:
    return True

  @property
  @override
  def pathsep(self) -> str:
    return ";"

  @property
  @override
  def os_name(self) -> str:
    return "win"

  @property
  @override
  def model(self) -> str:
    # TODO: implement
    return ""

  def cmd_stdout(self, *args, **kwargs) -> str:
    cmd = ["cmd", "/c", *args]
    return self.sh_stdout(*cmd, **kwargs)

  def powershell_stdout(self, *args, **kwargs) -> str:
    cmd = ["powershell", "-c", *args]
    return self.sh_stdout(*cmd, **kwargs)

  def _create_win32_input_api(self) -> Win32InputApi:
    return CtypesWin32InputApi()

  def _input_injector(self) -> WinInputInjector:
    if self._win_input_injector is None:
      self.assert_is_local()
      self._win_input_injector = WinInputInjector(
        self._create_win32_input_api(),
        sleep=self.sleep,
      )
    return self._win_input_injector

  @override
  def _setup_virtual_device(self, device: VirtualDeviceConfig) -> None:
    self._input_injector().setup_virtual_devices((device,))

  @override
  def teardown_virtual_devices(self) -> None:
    # Avoid creating the injector (and loading user32) just for teardown.
    if injector := self._win_input_injector:
      injector.teardown_virtual_devices()
    super().teardown_virtual_devices()

  @override
  def inject_input_events(
    self, device_name: str, events: Iterable[InputEvent]
  ) -> None:
    self._get_or_setup_virtual_device(device_name)
    self._input_injector().inject_input_events(device_name, events)

  @functools.cached_property
  @override
  def version_str(self) -> str:
    return self.cmd_stdout("ver").strip()

  @functools.cached_property
  @override
  def version(self) -> WinVersion:
    return WinVersion.parse(self.version_str)

  @functools.cached_property
  @override
  def cpu(self) -> str:
    return (
      self.powershell_stdout(
        "Get-CIMInstance -query 'select * from Win32_Processor' | ft Name",
      )
      .strip()
      .splitlines()[2]
      .strip()
    )

  @override
  def killall(self, process_name: str) -> None:
    if not process_name.lower().endswith(".exe"):
      process_name += ".exe"
    # https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/taskkill
    self.sh("taskkill", "/F", "/IM", process_name, check=False)

  @override
  def _raw_machine_arch(self) -> str:
    self.assert_is_local()
    # The method in base class doesn't always give the correct answer,
    # because it uses py_platform.machine, which give the architecture of
    # the Python binary. It is possible to run x64 Python on ARM Windows.
    cpu_caption = (
      self.powershell_stdout(
        "Get-CIMInstance -query 'select * from Win32_Processor' | ft Caption",
      )
      .strip()
      .splitlines()[2]
      .strip()
      .lower()
    )
    if cpu_caption.startswith("arm"):
      return "arm64" if "64-bit" in cpu_caption else "arm"
    return super()._raw_machine_arch()

  @override
  def uptime(self) -> dt.timedelta:
    """Parse powershell last boot time time-span into a timedelta object.
    Example Output:
    Days              : 14
    Hours             : 2
    Minutes           : 19
    Seconds           : 54
    Milliseconds      : 978
    Ticks             : 12179949789862
    TotalDays         : 14.0971641086366
    TotalHours        : 338.331938607278
    TotalMinutes      : 20299.9163164367
    TotalSeconds      : 1217994.9789862
    TotalMilliseconds : 1217994978.9862
    """
    uptime_output = self.powershell_stdout(
      "(New-TimeSpan -Start ("
      "Get-CimInstance Win32_OperatingSystem).LastBootUpTime"
      ")"
    )
    results = {}
    for line in uptime_output.splitlines():
      line = line.strip()
      if not line:
        continue
      unit, value = line.split(":", maxsplit=1)
      unit = unit.strip()
      value_f: float = float(value)
      results[unit] = value_f
    return dt.timedelta(
      days=results["Days"],
      hours=results["Hours"],
      minutes=results["Minutes"],
      seconds=results["Seconds"],
      milliseconds=results["Milliseconds"],
    )

  @override
  def search_binary(self, app_or_bin: pth.AnyPathLike) -> pth.AnyPath | None:
    self.assert_is_local()
    app_or_bin_path: pth.AnyPath = self.path(app_or_bin)
    if not app_or_bin_path.parts:
      raise ValueError("Got empty path")
    suffix = app_or_bin_path.suffix.lower()
    if suffix not in WIN_BINARY_SUFFIXES:
      suffixes_str = ", ".join(repr(s) for s in WIN_BINARY_SUFFIXES)
      raise ValueError(
        f"Expected executable path with {suffixes_str} suffix, "
        f"but got: {app_or_bin_path.name!r}"
      )
    if suffix == ".jar":
      if self.is_file(expanded_path := self.expanduser(app_or_bin_path)):
        return expanded_path
      return None
    if result_path := self.which(app_or_bin):
      if not self.exists(result_path):
        raise RuntimeError(f"Resolved binary {result_path} does not exist.")
      return result_path
    return self._search_binary_in_search_path(app_or_bin_path)

  @override
  def app_version(self, app_or_bin: pth.AnyPathLike) -> str:
    app_or_bin = self.path(app_or_bin)
    if not self.exists(app_or_bin):
      raise ValueError(f"Binary {app_or_bin} does not exist.")
    if version := self.sh_stdout(
      "powershell",
      "-command",
      f"(Get-Item '{app_or_bin}').VersionInfo.ProductVersion",
    ).strip():
      name = self.sh_stdout(
        "powershell",
        "-command",
        f"(Get-Item '{app_or_bin}').VersionInfo.ProductName",
      ).strip()
      return f"{name} {version}"
    try:
      # Fall back to command-line tools.
      if version := self.sh_stdout(app_or_bin, "--version").strip():
        return version
    except Exception as e:  # noqa: BLE001
      logging.debug("Failed to extract binary tool version: %s", e)
    raise ValueError(f"Could not extract version for {app_or_bin}")

  @override
  def rm(
    self, path: pth.AnyPathLike, dir: bool = False, missing_ok: bool = False
  ) -> None:
    """Remove a file or directory, retrying transient Windows lock errors."""
    for _, delay in self._RM_RETRY_WAIT_RANGE:
      try:
        super().rm(path, dir=dir, missing_ok=missing_ok)
        return
      except OSError as err:
        winerror = getattr(err, "winerror", None)
        if winerror not in self._TRANSIENT_RM_WINERRORS:
          raise
        logging.debug(
          "Retrying rm(%s) after WinError %s (sleeping %.1fs): %s",
          path,
          winerror,
          delay.total_seconds(),
          err,
        )
        self.sleep(delay)
    super().rm(path, dir=dir, missing_ok=missing_ok)

  @override
  def copy_dir(
    self,
    from_path: pth.AnyPathLike,
    to_path: pth.AnyPathLike,
    *,
    symlinks: bool = False,
    ignore_patterns: Sequence[str] = (),
    ignore_dangling_symlinks: bool = False,
    dirs_exist_ok: bool = False,
  ) -> pth.AnyPath:
    """Windows does not support symlinking without admin support.
    Copy symlink targets on Windows even when `symlinks=True`."""
    del symlinks
    return super().copy_dir(
      from_path,
      to_path,
      symlinks=False,
      ignore_patterns=ignore_patterns,
      ignore_dangling_symlinks=ignore_dangling_symlinks,
      dirs_exist_ok=dirs_exist_ok,
    )

  @override
  def symlink_or_copy(
    self,
    src: pth.AnyPathLike,
    dst: pth.AnyPathLike,
    *,
    relative: bool = False,
  ) -> pth.AnyPath:
    """Windows does not support symlinking without admin support.
    Copy files on windows but symlink everywhere else (see base Platform)."""
    del relative
    self.assert_is_local()
    dst_path = self.path(dst)
    shutil.copy(os.fspath(self.path(src)), os.fspath(dst_path))
    return dst_path

  @functools.cached_property
  def _clipboard_bin(self) -> TupleCmdArgs | None:
    if path := self.which("clip"):
      return (path,)
    return None

  @property
  @override
  def has_clipboard(self) -> bool:
    return self._clipboard_bin is not None

  @override
  def set_clipboard(self, text: str) -> None:
    assert self._clipboard_bin
    self.sh(*self._clipboard_bin, input=text.encode("utf-8"), check=True)

  def _create_win32_screen_capture_api(self) -> Win32ScreenCaptureApi:
    return CtypesWin32ScreenCaptureApi()

  @functools.cached_property
  def _screen_capture(self) -> WinScreenCapture:
    self.assert_is_local()
    return WinScreenCapture(self._create_win32_screen_capture_api())

  @override
  def display_resolution(self) -> DisplayResolution:
    return self._screen_capture.resolution()

  @override
  def screenshot(self, result_path: pth.AnyPath) -> None:
    self._screen_capture.save_png(self.local_path(result_path))

  @override
  def gpu_vram_used(self) -> dict[str, float]:
    # 1. Try nvidia-smi
    nvidia_smi = self.which("nvidia-smi")
    if not nvidia_smi:
      default_path = self.path(
        r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"
      )
      if self.exists(default_path):
        nvidia_smi = default_path

    if nvidia_smi:
      out = self.sh_stdout(
        nvidia_smi,
        "--query-gpu=memory.used",
        "--format=csv,noheader,nounits",
        check=False,
      )
      vram_dict: dict[str, float] = {}
      for i, line in enumerate(out.splitlines()):
        if line := line.strip():
          with contextlib.suppress(ValueError):
            vram_dict[f"gpu_{i}"] = float(line.split()[0])
      if vram_dict:
        return vram_dict

    # 2. Try WMIC / Performance Counters (DedicatedUsage + SharedUsage).
    # wmic.exe is no longer installed by default on newer Windows 11 builds.
    if not (wmic := Binaries.WMIC.search(self)):
      return super().gpu_vram_used()
    out = self.sh_stdout(
      wmic,
      "path",
      "Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory",
      "get",
      "DedicatedUsage,SharedUsage",
      check=False,
    )
    total_bytes = 0
    for line in out.splitlines():
      line = line.strip()
      if not line or "DedicatedUsage" in line:
        continue
      for part in line.split():
        if part.isdigit():
          total_bytes += int(part)
    if total_bytes > 0:
      return {"gpu_wmic": total_bytes / Size.MiB}

    return super().gpu_vram_used()

  @override
  def process_meminfo(
    self,
    process_name: str,
    timeout: dt.timedelta = dt.timedelta(seconds=10),
  ) -> list[ProcessMeminfo]:
    del timeout
    self.assert_is_local()
    target = process_name.lower()
    target_name = self.path(process_name).name.lower()
    meminfos: list[ProcessMeminfo] = []
    for proc in psutil.process_iter(
      ["pid", "name", "exe", "cmdline", "memory_info"]
    ):
      with contextlib.suppress(psutil.Error, OSError):
        if meminfo := self._extract_process_meminfo(proc, target, target_name):
          meminfos.append(meminfo)
    return meminfos

  def _extract_process_meminfo(
    self, proc: psutil.Process, target: str, target_name: str
  ) -> ProcessMeminfo | None:
    if not self._matches_process(proc, target, target_name):
      return None
    info = proc.info
    if not (mem := info.get("memory_info")):
      return None
    name = info.get("name") or ""
    cmdline_list = info.get("cmdline") or []
    proc_type = next(
      (arg for arg in cmdline_list if arg.startswith("--type=")), ""
    )
    short_name = f"{name or target_name} {proc_type}".strip()
    return ProcessMeminfo(
      pid=int(info["pid"]),
      name=short_name,
      pss_total=int(mem.private) // 1024,
      rss_total=int(mem.rss) // 1024,
      swap_total=0,
    )

  def _matches_process(
    self, proc: psutil.Process, target: str, target_name: str
  ) -> bool:
    info = proc.info
    if (exe := info.get("exe")) and exe.lower() == target:
      return True
    if (name := info.get("name")) and name.lower() in (
      target,
      target_name,
      f"{target}.exe",
    ):
      return True
    if (cmdline := info.get("cmdline")) and cmdline[0].lower() == target:
      return True
    return False

  @override
  def system_meminfo(
    self,
    timeout: dt.timedelta = dt.timedelta(seconds=10),
  ) -> dict[str, float]:
    del timeout
    self.assert_is_local()
    vm = psutil.virtual_memory()
    return {
      "total_ram_kb": float(vm.total // 1024),
      "free_kb": float(vm.available // 1024),
      "dma_buf_kb": 0.0,
    }

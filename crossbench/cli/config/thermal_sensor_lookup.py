# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import dataclasses
import threading
from typing import TYPE_CHECKING, Final, Self, override

from crossbench import config as cb_config
from crossbench import exception
from crossbench.cli.config.device_model_lookup import DeviceModelLookup
from crossbench.parse import ObjectParser, PathParser
from crossbench.plt.thermal import DEFAULT_HAL_SENSOR_RE, ThermalSensorPattern

if TYPE_CHECKING:
  from crossbench import path as pth
  from crossbench.plt.base import Platform
  from crossbench.plt.types import PlatformKey


@dataclasses.dataclass(frozen=True)
class ThermalSensorLookup(DeviceModelLookup[ThermalSensorPattern]):
  """Maps Android device model regexes to HAL thermal sensor name regexes.

  Example:
    {
      "Pixel (?:10|10a)\\\\b.*": "soc_therm",
      "SM-S948.*": "AP",
      "CPH2581": "CPU[0-7]"
    }
  """

  @classmethod
  def public_path(cls) -> pth.LocalPath:
    return (
      cb_config.config_dir()
      / "probe"
      / "thermal_monitor"
      / "sensor_mapping.hjson"
    )

  @classmethod
  def internal_path(cls) -> pth.LocalPath:
    return (
      cb_config.root_dir()
      / "internal"
      / "config"
      / "probe"
      / "thermal_monitor"
      / "sensor_mapping.hjson"
    )

  @classmethod
  @override
  def _parse_entry_value(
    cls, model_pattern: str, raw_value: object
  ) -> ThermalSensorPattern:
    entry_name = f"thermal sensor for '{model_pattern}'"
    sensor_str = ObjectParser.non_empty_str(raw_value, entry_name)
    return ObjectParser.regexp(sensor_str, entry_name)

  @classmethod
  @override
  def parse_hjson_path(cls, path: pth.LocalPathLike, **kwargs: object) -> Self:
    # Sensor values are regex strings, not relative paths, so skip the base
    # class's process-wide chdir, which races across parallel run threads.
    with exception.annotate_argparsing(f"Parsing {cls.__name__} file: {path}"):
      file_path = PathParser.existing_file_path(path)
      raw_mapping = ObjectParser.dict(
        ObjectParser.hjson_file(file_path), name=str(file_path)
      )
      result = cls.parse_dict(raw_mapping, **kwargs)
    return result

  @classmethod
  def load_default(cls) -> Self:
    lookup = cls.parse(cls.public_path())
    internal_path = cls.internal_path()
    if internal_path.is_file():
      lookup = lookup.merge(cls.parse(internal_path))
    return lookup

  def resolve_platform(self, platform: Platform) -> ThermalSensorPattern:
    try:
      mapped_sensor = self.resolve(platform.model)
    except ValueError as e:
      raise cb_config.ConfigError(str(e)) from e
    return mapped_sensor or DEFAULT_HAL_SENSOR_RE


class ThermalSensorResolver:
  """Thread-safe cache of thermal sensor lookups and per-platform regexes."""

  def __init__(self) -> None:
    self._lock: Final[threading.Lock] = threading.Lock()
    self._lookup: ThermalSensorLookup | None = None
    self._cache: Final[dict[PlatformKey, ThermalSensorPattern]] = {}

  def resolve(self, platform: Platform) -> ThermalSensorPattern:
    cache_key = platform.key
    with self._lock:
      if cached := self._cache.get(cache_key):
        return cached
      if self._lookup is None:
        self._lookup = ThermalSensorLookup.load_default()
      resolved = self._lookup.resolve_platform(platform)
      self._cache[cache_key] = resolved
      return resolved

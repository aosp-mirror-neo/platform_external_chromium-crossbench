# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import abc
import argparse
import dataclasses
import inspect
from typing import TYPE_CHECKING, ClassVar, Final, Self, cast, override

from crossbench import exception
from crossbench.config import ConfigObject, ConfigParser, UnusedPropertiesMode
from crossbench.runner.cooldown.gates.gate_type import CooldownGateType

if TYPE_CHECKING:
  import datetime as dt

  from crossbench.plt.base import Platform
  from crossbench.runner.cooldown.config import CooldownConfig


class CooldownCheck(abc.ABC):
  """Base per-run state machine for a single latching cooldown condition."""

  def __init__(self) -> None:
    self._is_done: bool = False

  @property
  def is_done(self) -> bool:
    return self._is_done

  def mark_done(self) -> None:
    self._is_done = True

  @abc.abstractmethod
  def evaluate(self, elapsed: dt.timedelta, platform: Platform) -> None:
    """Evaluates device state and calls mark_done() once satisfied."""

  def on_timeout(self) -> bool:
    """Returns True if final state is acceptable at timeout, else False."""
    return self._is_done


class CooldownGateTypeConfigParser(ConfigParser[CooldownGateType]):
  """Parser that extracts the gate type discriminator without warning on
  gate-specific properties."""

  def __init__(self) -> None:
    super().__init__(
      CooldownGateType, unused_properties_mode=UnusedPropertiesMode.IGNORE
    )
    self.add_argument(
      "type",
      aliases=("gate",),
      type=CooldownGateType,
      choices=CooldownGateType,
      required=True,
      help="Cooldown gate type.",
    )

  @override
  def new_instance_from_kwargs(
    self, kwargs: dict[str, object]
  ) -> CooldownGateType:
    gate_type = kwargs["type"]
    assert isinstance(gate_type, CooldownGateType)
    return gate_type


_COOLDOWN_GATE_TYPE_PARSER: Final = CooldownGateTypeConfigParser()

# Registry populated by crossbench.runner.cooldown.gates.all.
COOLDOWN_GATES: Final[dict[CooldownGateType, type[CooldownGate]]] = {}


@dataclasses.dataclass(frozen=True)
class CooldownGate(ConfigObject, metaclass=abc.ABCMeta):
  """Base immutable configuration for a single cooldown gate.

  Supports polymorphic parsing by `type` (alias: `gate`) from dictionaries or
  inline HJSON, as well as compact string shorthand using the gate type name
  (e.g. `"os_throttled"`). Each gate validates its own options and creates a
  fresh per-run `CooldownCheck` state machine via `create_check()`.
  """

  TYPE: ClassVar[CooldownGateType]

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    if not value:
      raise argparse.ArgumentTypeError("Cannot parse empty cooldown gate")
    if cls is CooldownGate or inspect.isabstract(cls):
      gate_type = CooldownGateType.parse(value)
      gate_cls = COOLDOWN_GATES[gate_type]
      with exception.annotate_argparsing(
        f'Parsing CooldownGate "{gate_type}":'
      ):
        gate = gate_cls.config_parser().parse({})
      assert isinstance(gate, cls), f"Expected {cls} but got {type(gate)}"
      return cast(Self, gate)
    raise argparse.ArgumentTypeError(
      f"{cls.__name__} does not support string parsing: {value!r}"
    )

  @classmethod
  @override
  def parse_dict(cls, config: dict[str, object], **kwargs: object) -> Self:
    if cls is not CooldownGate and not inspect.isabstract(cls):
      if "type" in config or "gate" in config:
        gate_type = _COOLDOWN_GATE_TYPE_PARSER.parse(config)
        if gate_type is not cls.TYPE:
          raise argparse.ArgumentTypeError(
            f"Expected gate type '{cls.TYPE}', got '{gate_type}'"
          )
        config = dict(config)
        config.pop("type", None)
        config.pop("gate", None)
      return super().parse_dict(config, **kwargs)

    gate_type = _COOLDOWN_GATE_TYPE_PARSER.parse(config)
    gate_cls = COOLDOWN_GATES[gate_type]
    config = dict(config)
    config.pop("type", None)
    config.pop("gate", None)

    with exception.annotate_argparsing(
      f'Parsing CooldownGate details ...{{ type: "{gate_type}", ...}}:'
    ):
      gate = gate_cls.config_parser().parse(config, **kwargs)
    assert isinstance(gate, cls), f"Expected {cls} but got {type(gate)}"
    return cast(Self, gate)

  @classmethod
  @override
  def config_parser(cls) -> ConfigParser[Self]:
    return ConfigParser(cls)

  def validate_for_config(self, config: CooldownConfig) -> None:
    """Validates this gate against parent CooldownConfig parameters."""
    del config

  def validate_platform(self, platform: Platform) -> None:
    """Raises ValueError if this gate is unsupported on platform."""
    del platform

  @abc.abstractmethod
  def create_check(self) -> CooldownCheck:
    """Returns a fresh per-run CooldownCheck instance for this gate."""

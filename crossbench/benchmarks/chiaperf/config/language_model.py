# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from typing import Final

from .base import ChiaPerfApiConfig, ChiaPerfModelConfig, ChiaPerfSubstoryConfig

_MTP_FEATURES: Final[tuple[str, ...]] = ("OnDeviceModelSpeculativeDecoding",)

LANGUAGE_MODEL_API: Final[ChiaPerfApiConfig] = ChiaPerfApiConfig.create(
  name="language_model",
  js_global="LanguageModel",
  base_features=(
    (
      "OnDeviceModelPerformanceParams:"
      "compatible_on_device_performance_classes/*"
    ),
    "OnDeviceModelIdleTimeout:on_device_model_idle_timeout/10s",
    "OnDeviceAiDefaultEnabled",
  ),
  default_model="default",
  default_substories=(
    "language_model",
    "multimodal_image",
    "multimodal_images",
    "multimodal_audio",
  ),
  models=(
    ChiaPerfModelConfig("default"),
    ChiaPerfModelConfig(
      "v4",
      features=(
        "OnDeviceModelConversationBackend",
        "AIApiFoundationalModel:model_version/v4",
      ),
    ),
  ),
  substories=(
    ChiaPerfSubstoryConfig("language_model"),
    ChiaPerfSubstoryConfig("multimodal_image"),
    ChiaPerfSubstoryConfig("multimodal_images"),
    ChiaPerfSubstoryConfig("multimodal_audio"),
    ChiaPerfSubstoryConfig("multimodal_multiturn"),
    ChiaPerfSubstoryConfig("mtp_summary", features=_MTP_FEATURES),
    ChiaPerfSubstoryConfig("mtp_flight", features=_MTP_FEATURES),
    ChiaPerfSubstoryConfig("mtp_emoji", features=_MTP_FEATURES),
    # Article summary with constrained decoding (responseConstraint).
    ChiaPerfSubstoryConfig("mtp_constrained_summary", features=_MTP_FEATURES),
    ChiaPerfSubstoryConfig(
      "tool_calling",
      features=("AIPromptAPIToolUse",),
      model="v4",
    ),
  ),
)

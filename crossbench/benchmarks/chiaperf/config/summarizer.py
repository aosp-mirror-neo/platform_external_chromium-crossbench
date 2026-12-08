# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from typing import Final

from .base import ChiaPerfApiConfig, ChiaPerfModelConfig, ChiaPerfSubstoryConfig

_MTP_FEATURES: Final[tuple[str, ...]] = ("OnDeviceModelSpeculativeDecoding",)

SUMMARIZER_API: Final[ChiaPerfApiConfig] = ChiaPerfApiConfig.create(
  name="summarizer",
  js_global="Summarizer",
  base_features=(
    (
      "OnDeviceModelPerformanceParams:"
      "compatible_on_device_performance_classes/*"
    ),
    "OnDeviceModelIdleTimeout:on_device_model_idle_timeout/10s",
    "OnDeviceAiDefaultEnabled",
    "AISummarizationAPI",
  ),
  default_model="default",
  default_substories=(
    "tldr_short",
    "key_points_medium",
    "headline_short",
    "long_article_tldr",
  ),
  models=(
    ChiaPerfModelConfig("default"),
    ChiaPerfModelConfig(
      "v4",
      features=(
        "OnDeviceModelConversationBackend",
        "OptimizationGuideManifestBroker",
        "AIApiFoundationalModel:model_version/v4",
      ),
    ),
    ChiaPerfModelConfig.create(
      "speed",
      features=(
        "AISummarizationPerformancePreference",
        "OptimizationGuideManifestBroker",
      ),
      url_params={"preference": "speed"},
    ),
  ),
  substories=(
    ChiaPerfSubstoryConfig("tldr_short"),
    ChiaPerfSubstoryConfig("key_points_medium"),
    ChiaPerfSubstoryConfig("headline_short"),
    ChiaPerfSubstoryConfig("long_article_tldr"),
    # Chrome's 'speed' preference rejects type='teaser' and sharedContext
    # (IsSpeedPreferenceCompatible).
    ChiaPerfSubstoryConfig("teaser_context", excluded_models=("speed",)),
    # MTP speculative decoding requires a model with an MTP drafter (Gemma 4 /
    # v4); Nano v3 does not ship a drafter.
    ChiaPerfSubstoryConfig(
      "mtp_tldr",
      features=_MTP_FEATURES,
      model="v4",
    ),
    ChiaPerfSubstoryConfig(
      "mtp_key_points",
      features=_MTP_FEATURES,
      model="v4",
    ),
  ),
)

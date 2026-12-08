# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from typing import Final

from .base import ChiaPerfApiConfig, ChiaPerfModelConfig, ChiaPerfSubstoryConfig

# Decisions API stories, see
# https://github.com/explainers-by-googlers/decisions-api.
#
# Each backend is a model selector: `--model=<backend>` sets the backend that
# `DecisionModel.create()` uses, so each backend gets its own perf series. See
# `GetEnabledDecisionModelBackends()` in chrome/browser/ai/ai_manager.cc.
# TODO(crbug.com/565849508): Add the Laya backends once they create sessions.
DECISION_MODEL_API: Final[ChiaPerfApiConfig] = ChiaPerfApiConfig.create(
  name="decision_model",
  js_global="DecisionModel",
  base_features=(
    (
      "OnDeviceModelPerformanceParams:"
      "compatible_on_device_performance_classes/*"
    ),
    "OnDeviceModelIdleTimeout:on_device_model_idle_timeout/10s",
    "OnDeviceAiDefaultEnabled",
  ),
  default_model="embedding_gemma_v1",
  default_substories=(
    "intent_routing",
    "search_filters",
    "draft_typing",
    "feed_ranking",
  ),
  models=(
    ChiaPerfModelConfig.create(
      "embedding_gemma_v1",
      features=("AIDecisionModelAPI:backend/embedding_gemma_v1",),
    ),
    ChiaPerfModelConfig.create(
      "gemma4_cpu",
      features=(
        "AIDecisionModelAPI:backend/language_model",
        "OptimizationGuideManifestBroker",
        "AIApiFoundationalModel:model_version/v4",
        # TODO(crbug.com/571218294): Drop once Session::Score() on
        # clones works on GPU.
        "OnDeviceModelForceCpuBackend",
      ),
      # Scoring each option takes about a second on CPU, so run a
      # smaller workload to stay within the page timeout.
      url_params={"budget": "small"},
    ),
  ),
  substories=(
    ChiaPerfSubstoryConfig("intent_routing"),
    ChiaPerfSubstoryConfig("search_filters"),
    ChiaPerfSubstoryConfig("draft_typing"),
    ChiaPerfSubstoryConfig("feed_ranking"),
  ),
)

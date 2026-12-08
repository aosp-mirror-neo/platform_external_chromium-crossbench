# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import datetime as dt
import unittest

from immutabledict import immutabledict

from crossbench.benchmarks.chiaperf.config.base import (
  ChiaPerfApiConfig,
  ChiaPerfModelConfig,
  ChiaPerfSubstoryConfig,
)
from crossbench.benchmarks.chiaperf.config.decision_model import (
  DECISION_MODEL_API,
)
from crossbench.benchmarks.chiaperf.config.language_model import (
  LANGUAGE_MODEL_API,
)
from crossbench.benchmarks.chiaperf.config.registry import (
  API_CONFIGS,
  ChiaPerfApiRegistry,
  get_api_config,
)
from crossbench.benchmarks.chiaperf.config.summarizer import SUMMARIZER_API
from tests import test_helper


class ChiaPerfConfigTestCase(unittest.TestCase):
  def test_model_config_parse(self) -> None:
    short_cfg = ChiaPerfModelConfig.parse("v4")
    self.assertEqual(short_cfg, ChiaPerfModelConfig(name="v4"))
    self.assertEqual(ChiaPerfModelConfig.parse_str("v4"), short_cfg)

    dict_cfg = ChiaPerfModelConfig.parse(
      {
        "name": "v4",
        "features": ["OnDeviceModelConversationBackend", "Foo"],
      }
    )
    self.assertEqual(
      dict_cfg,
      ChiaPerfModelConfig(
        name="v4",
        features=("OnDeviceModelConversationBackend", "Foo"),
      ),
    )

    hjson_cfg = ChiaPerfModelConfig.parse("{name: 'v4', features: ['Foo']}")
    self.assertEqual(
      hjson_cfg, ChiaPerfModelConfig(name="v4", features=("Foo",))
    )

    with self.assertRaises(argparse.ArgumentTypeError):
      ChiaPerfModelConfig.parse("")
    with self.assertRaises(argparse.ArgumentTypeError):
      ChiaPerfModelConfig.parse({})

  def test_model_config_url_params(self) -> None:
    self.assertEqual(ChiaPerfModelConfig("v4").url_params, immutabledict())
    self.assertEqual(
      ChiaPerfModelConfig.parse("v4").url_params, immutabledict()
    )

    cfg = ChiaPerfModelConfig.create("slow", url_params={"budget": "small"})
    self.assertIsInstance(cfg.url_params, immutabledict)
    self.assertEqual(cfg.url_params, immutabledict({"budget": "small"}))
    self.assertIsInstance(hash(cfg), int)
    self.assertEqual(
      ChiaPerfModelConfig.parse(
        {
          "name": "slow",
          "url_params": {
            "budget": "small",
          },
        }
      ),
      cfg,
    )
    self.assertEqual(
      ChiaPerfModelConfig.parse(
        "{name: 'slow', url_params: {budget: 'small'}}"
      ),
      cfg,
    )

    for reserved in ("api", "stories"):
      with self.assertRaises(ValueError):
        ChiaPerfModelConfig.create("slow", url_params={reserved: "other"})
    with self.assertRaises(argparse.ArgumentTypeError):
      ChiaPerfModelConfig.create("slow", url_params={"budget": ""})
    with self.assertRaises(argparse.ArgumentTypeError):
      ChiaPerfModelConfig.parse({"name": "slow", "url_params": {"budget": 1}})
    with self.assertRaises(argparse.ArgumentTypeError):
      ChiaPerfModelConfig.parse({"name": "slow", "url_params": ["budget"]})

  def test_substory_config_parse(self) -> None:
    short_cfg = ChiaPerfSubstoryConfig.parse("writer_short")
    self.assertEqual(short_cfg, ChiaPerfSubstoryConfig(name="writer_short"))
    self.assertEqual(
      ChiaPerfSubstoryConfig.parse_str("writer_short"), short_cfg
    )

    dict_cfg = ChiaPerfSubstoryConfig.parse(
      {
        "name": "writer_long",
        "features": ["FeatureA"],
        "model": "v4",
      }
    )
    self.assertEqual(
      dict_cfg,
      ChiaPerfSubstoryConfig(
        name="writer_long",
        features=("FeatureA",),
        model="v4",
      ),
    )

    hjson_cfg = ChiaPerfSubstoryConfig.parse(
      "{name: 'writer_long', features: ['FeatureA'], model: 'v4'}"
    )
    self.assertEqual(hjson_cfg, dict_cfg)

    excluded_cfg = ChiaPerfSubstoryConfig.parse(
      {
        "name": "writer_teaser",
        "excluded_models": ["speed"],
      }
    )
    self.assertEqual(
      excluded_cfg,
      ChiaPerfSubstoryConfig(
        name="writer_teaser",
        excluded_models=("speed",),
      ),
    )
    self.assertEqual(
      ChiaPerfSubstoryConfig.parse(
        "{name: 'writer_teaser', excluded_models: ['speed']}"
      ),
      excluded_cfg,
    )

    with self.assertRaises(argparse.ArgumentTypeError):
      ChiaPerfSubstoryConfig.parse("")
    with self.assertRaises(argparse.ArgumentTypeError):
      ChiaPerfSubstoryConfig.parse({})
    with self.assertRaises(ValueError):
      ChiaPerfSubstoryConfig(
        name="writer_long", model="v4", excluded_models=("speed",)
      )
    with self.assertRaises(argparse.ArgumentTypeError):
      ChiaPerfSubstoryConfig.parse(
        {
          "name": "writer_long",
          "model": "v4",
          "excluded_models": ["speed"],
        }
      )

  def test_api_config_substory_duration(self) -> None:
    default_cfg = ChiaPerfApiConfig.parse("writer:Writer")
    self.assertEqual(default_cfg.substory_duration, dt.timedelta(seconds=100))

    custom_cfg = ChiaPerfApiConfig.parse(
      {
        "name": "writer",
        "js_global": "Writer",
        "substory_duration": "5m",
      }
    )
    self.assertEqual(custom_cfg.substory_duration, dt.timedelta(minutes=5))

    for invalid in (0, -1):
      with self.assertRaises(argparse.ArgumentTypeError):
        ChiaPerfApiConfig.parse(
          {
            "name": "writer",
            "js_global": "Writer",
            "substory_duration": invalid,
          }
        )
      with self.assertRaises(argparse.ArgumentTypeError):
        ChiaPerfApiConfig.create(
          name="writer",
          js_global="Writer",
          substory_duration=dt.timedelta(seconds=invalid),
        )

  def test_api_config_parse(self) -> None:
    short_cfg = ChiaPerfApiConfig.parse("language_model:LanguageModel")
    self.assertEqual(
      short_cfg,
      ChiaPerfApiConfig.create(
        name="language_model", js_global="LanguageModel"
      ),
    )
    self.assertEqual(
      ChiaPerfApiConfig.parse_str("language_model:LanguageModel"),
      short_cfg,
    )
    self.assertIsInstance(hash(short_cfg), int)

    dict_cfg = ChiaPerfApiConfig.parse(
      {
        "name": "writer",
        "js_global": "Writer",
        "base_features": ["AIWriterAPI"],
        "default_model": "v1",
        "default_substories": ["writer_short"],
        "models": [
          {
            "name": "v1",
            "features": ["WriterModelV1"],
          }
        ],
        "substories": [
          "writer_short",
          {
            "name": "writer_long",
            "features": ["FeatureB"],
            "model": "v1",
          },
        ],
      }
    )
    self.assertEqual(dict_cfg.name, "writer")
    self.assertEqual(dict_cfg.js_global, "Writer")
    self.assertEqual(dict_cfg.base_features, ("AIWriterAPI",))
    self.assertEqual(dict_cfg.default_model, "v1")
    self.assertEqual(dict_cfg.default_substories, ("writer_short",))
    self.assertIsInstance(dict_cfg.models, immutabledict)
    self.assertIsInstance(dict_cfg.substories, immutabledict)
    self.assertIsInstance(hash(dict_cfg), int)
    self.assertEqual(
      dict_cfg.get_model_config("v1"),
      ChiaPerfModelConfig(name="v1", features=("WriterModelV1",)),
    )
    self.assertEqual(
      dict_cfg.get_substory_config("writer_short"),
      ChiaPerfSubstoryConfig(name="writer_short"),
    )
    self.assertEqual(
      dict_cfg.get_substory_config("writer_long"),
      ChiaPerfSubstoryConfig(
        name="writer_long",
        features=("FeatureB",),
        model="v1",
      ),
    )

    with self.assertRaises(argparse.ArgumentTypeError):
      ChiaPerfApiConfig.parse("missing_colon")
    with self.assertRaises(argparse.ArgumentTypeError):
      ChiaPerfApiConfig.parse(
        {
          "name": "writer",
          "js_global": "Writer",
          "models": ["v1", "v1"],
        }
      )
    with self.assertRaises(argparse.ArgumentTypeError):
      ChiaPerfApiConfig.parse(
        {
          "name": "writer",
          "js_global": "Writer",
          "substories": ["short", "short"],
        }
      )
    with self.assertRaises(ValueError):
      ChiaPerfApiConfig.create(
        name="writer",
        js_global="Writer",
        models=immutabledict({"v1": ChiaPerfModelConfig("mismatch")}),
      )
    with self.assertRaises(ValueError):
      ChiaPerfApiConfig.create(
        name="writer",
        js_global="Writer",
        substories=immutabledict(
          {
            "writer_short": ChiaPerfSubstoryConfig("mismatch"),
          }
        ),
      )
    with self.assertRaises(ValueError):
      ChiaPerfApiConfig.create(
        name="writer",
        js_global="window.Writer",
      )
    with self.assertRaises(ValueError):
      ChiaPerfApiConfig.create(
        name="writer",
        js_global="Writer",
        default_model="unknown_model",
        models=(ChiaPerfModelConfig("v1"),),
      )
    with self.assertRaises(ValueError):
      ChiaPerfApiConfig.create(
        name="writer",
        js_global="Writer",
        default_model="v1",
        models=(ChiaPerfModelConfig("v1"),),
        substories=(
          ChiaPerfSubstoryConfig("writer_short", model="unknown_model"),
        ),
      )
    with self.assertRaises(ValueError):
      ChiaPerfApiConfig.create(
        name="writer",
        js_global="Writer",
        default_model="v1",
        models=(ChiaPerfModelConfig("v1"),),
        substories=(
          ChiaPerfSubstoryConfig(
            "writer_short", excluded_models=("unknown_model",)
          ),
        ),
      )
    with self.assertRaises(ValueError):
      ChiaPerfApiConfig.create(
        name="writer",
        js_global="Writer",
        default_model="v1",
        default_substories=("writer_short",),
        models=(ChiaPerfModelConfig("v1"),),
        substories=(
          ChiaPerfSubstoryConfig("writer_short", excluded_models=("v1",)),
        ),
      )
    with self.assertRaises(ValueError):
      ChiaPerfApiConfig.create(
        name="writer",
        js_global="Writer",
        default_substories=("unknown_substory",),
        substories=(ChiaPerfSubstoryConfig("writer_short"),),
      )

  def test_language_model_api_config_resolution(self) -> None:
    self.assertIn("language_model", API_CONFIGS)
    api_cfg = get_api_config("language_model")
    self.assertEqual(api_cfg, LANGUAGE_MODEL_API)
    self.assertEqual(
      ChiaPerfApiRegistry.get("language_model"), LANGUAGE_MODEL_API
    )
    self.assertEqual(api_cfg.js_global, "LanguageModel")
    self.assertEqual(
      LANGUAGE_MODEL_API.base_features,
      (
        (
          "OnDeviceModelPerformanceParams:"
          "compatible_on_device_performance_classes/*"
        ),
        "OnDeviceModelIdleTimeout:on_device_model_idle_timeout/10s",
        "OnDeviceAiDefaultEnabled",
      ),
    )

    with self.assertRaises(ValueError) as cm_err:
      get_api_config("language_modl")
    self.assertIn("language_model", str(cm_err.exception))
    with self.assertRaises(ValueError):
      api_cfg.get_model_config("unknown_model")
    with self.assertRaises(ValueError):
      api_cfg.get_substory_config("unknown_substory")
    with self.assertRaises(ValueError):
      api_cfg.resolve_model_name("language_model", model="")
    with self.assertRaises(ValueError):
      api_cfg.resolve_features(("language_model",), model="")
    with self.assertRaises(ValueError):
      api_cfg.resolve_model_name("tool_calling", model="default")
    self.assertEqual(
      api_cfg.resolve_model_name("tool_calling", model="v4"), "v4"
    )

    self.assertEqual(
      api_cfg.resolve_features(()),
      LANGUAGE_MODEL_API.base_features,
    )
    self.assertEqual(
      api_cfg.resolve_features(("language_model",)),
      LANGUAGE_MODEL_API.base_features,
    )
    self.assertEqual(
      api_cfg.resolve_features(("mtp_summary",)),
      LANGUAGE_MODEL_API.base_features + ("OnDeviceModelSpeculativeDecoding",),
    )
    self.assertEqual(
      api_cfg.resolve_features(("tool_calling",)),
      LANGUAGE_MODEL_API.base_features
      + (
        "AIPromptAPIToolUse",
        "OnDeviceModelConversationBackend",
        "AIApiFoundationalModel:model_version/v4",
      ),
    )
    self.assertEqual(
      api_cfg.resolve_features(("language_model",), model="v4"),
      LANGUAGE_MODEL_API.base_features
      + (
        "OnDeviceModelConversationBackend",
        "AIApiFoundationalModel:model_version/v4",
      ),
    )

    api_cfg.validate_combined_substories(("mtp_summary", "mtp_flight"))
    with self.assertRaises(ValueError):
      api_cfg.validate_combined_substories(("language_model", "mtp_summary"))
    with self.assertRaises(ValueError):
      api_cfg.validate_combined_substories(("language_model", "tool_calling"))

  def test_resolve_url_params(self) -> None:
    api_cfg = ChiaPerfApiConfig.create(
      name="writer",
      js_global="Writer",
      default_model="fast",
      models=(
        ChiaPerfModelConfig("fast"),
        ChiaPerfModelConfig.create("slow", url_params={"budget": "small"}),
      ),
      substories=(
        ChiaPerfSubstoryConfig("short"),
        ChiaPerfSubstoryConfig("long", model="slow"),
      ),
    )
    small = immutabledict({"budget": "small"})
    self.assertEqual(api_cfg.resolve_url_params(), immutabledict())
    self.assertEqual(api_cfg.resolve_url_params(model="slow"), small)
    self.assertEqual(api_cfg.resolve_url_params(("short",)), immutabledict())
    self.assertEqual(api_cfg.resolve_url_params(("long",)), small)
    self.assertEqual(
      api_cfg.resolve_url_params(("short",), model="slow"), small
    )
    with self.assertRaises(ValueError):
      api_cfg.resolve_url_params(("long",), model="fast")

  def test_decision_model_api_config_resolution(self) -> None:
    self.assertIn("decision_model", API_CONFIGS)
    self.assertEqual(get_api_config("decision_model"), DECISION_MODEL_API)
    self.assertEqual(DECISION_MODEL_API.js_global, "DecisionModel")
    self.assertEqual(
      DECISION_MODEL_API.base_features, LANGUAGE_MODEL_API.base_features
    )
    self.assertEqual(DECISION_MODEL_API.default_model, "embedding_gemma_v1")
    self.assertEqual(
      DECISION_MODEL_API.default_substories,
      DECISION_MODEL_API.all_substory_names,
    )
    DECISION_MODEL_API.validate_combined_substories(
      DECISION_MODEL_API.default_substories
    )

    self.assertEqual(
      DECISION_MODEL_API.resolve_features(("intent_routing",)),
      DECISION_MODEL_API.base_features
      + ("AIDecisionModelAPI:backend/embedding_gemma_v1",),
    )
    self.assertEqual(
      DECISION_MODEL_API.resolve_url_params(("intent_routing",)),
      immutabledict(),
    )
    self.assertIn(
      "AIDecisionModelAPI:backend/language_model",
      DECISION_MODEL_API.resolve_features(
        ("intent_routing",), model="gemma4_cpu"
      ),
    )
    self.assertEqual(
      DECISION_MODEL_API.resolve_url_params(
        ("intent_routing",), model="gemma4_cpu"
      ),
      immutabledict({"budget": "small"}),
    )

  def test_summarizer_api_config_resolution(self) -> None:
    self.assertIn("summarizer", API_CONFIGS)
    self.assertEqual(get_api_config("summarizer"), SUMMARIZER_API)
    self.assertEqual(SUMMARIZER_API.js_global, "Summarizer")
    self.assertEqual(
      SUMMARIZER_API.base_features,
      LANGUAGE_MODEL_API.base_features + ("AISummarizationAPI",),
    )
    self.assertEqual(SUMMARIZER_API.default_model, "default")
    self.assertEqual(
      SUMMARIZER_API.default_substories,
      (
        "tldr_short",
        "key_points_medium",
        "headline_short",
        "long_article_tldr",
      ),
    )
    for opt_in in ("teaser_context", "mtp_tldr", "mtp_key_points"):
      self.assertIn(opt_in, SUMMARIZER_API.all_substory_names)
      self.assertNotIn(opt_in, SUMMARIZER_API.default_substories)

    SUMMARIZER_API.validate_combined_substories(
      SUMMARIZER_API.default_substories
    )
    SUMMARIZER_API.validate_combined_substories(("mtp_tldr", "mtp_key_points"))
    with self.assertRaises(ValueError):
      SUMMARIZER_API.validate_combined_substories(("tldr_short", "mtp_tldr"))

    self.assertEqual(
      SUMMARIZER_API.resolve_features(("tldr_short",)),
      SUMMARIZER_API.base_features,
    )
    self.assertEqual(
      SUMMARIZER_API.resolve_url_params(("tldr_short",)),
      immutabledict(),
    )
    self.assertEqual(
      SUMMARIZER_API.resolve_features(("tldr_short",), model="v4"),
      SUMMARIZER_API.base_features
      + (
        "OnDeviceModelConversationBackend",
        "OptimizationGuideManifestBroker",
        "AIApiFoundationalModel:model_version/v4",
      ),
    )
    self.assertEqual(
      SUMMARIZER_API.resolve_url_params(("tldr_short",), model="v4"),
      immutabledict(),
    )
    self.assertEqual(
      SUMMARIZER_API.resolve_features(("tldr_short",), model="speed"),
      SUMMARIZER_API.base_features
      + (
        "AISummarizationPerformancePreference",
        "OptimizationGuideManifestBroker",
      ),
    )
    self.assertEqual(
      SUMMARIZER_API.resolve_url_params(("tldr_short",), model="speed"),
      immutabledict({"preference": "speed"}),
    )
    mtp_features = SUMMARIZER_API.base_features + (
      "OnDeviceModelSpeculativeDecoding",
      "OnDeviceModelConversationBackend",
      "OptimizationGuideManifestBroker",
      "AIApiFoundationalModel:model_version/v4",
    )
    self.assertEqual(SUMMARIZER_API.resolve_model_name("mtp_tldr"), "v4")
    self.assertEqual(SUMMARIZER_API.resolve_model_name("mtp_key_points"), "v4")
    self.assertEqual(
      SUMMARIZER_API.resolve_features(("mtp_tldr",)), mtp_features
    )
    self.assertEqual(
      SUMMARIZER_API.resolve_features(("mtp_tldr",), model="v4"), mtp_features
    )
    with self.assertRaises(ValueError):
      SUMMARIZER_API.resolve_model_name("teaser_context", model="speed")
    self.assertEqual(
      SUMMARIZER_API.resolve_model_name("teaser_context", model="v4"), "v4"
    )
    for mtp_story in ("mtp_tldr", "mtp_key_points"):
      for incompatible_model in ("default", "speed"):
        with self.assertRaises(ValueError):
          SUMMARIZER_API.resolve_model_name(mtp_story, model=incompatible_model)
      self.assertEqual(
        SUMMARIZER_API.resolve_model_name(mtp_story, model="v4"), "v4"
      )


if __name__ == "__main__":
  test_helper.run_pytest(__file__)

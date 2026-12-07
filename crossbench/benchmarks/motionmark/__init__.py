# Copyright 2023 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from crossbench.benchmarks.motionmark.motionmark_1_0 import (
  MotionMark10Benchmark,
)
from crossbench.benchmarks.motionmark.motionmark_1_1 import (
  MotionMark11Benchmark,
)
from crossbench.benchmarks.motionmark.motionmark_1_2 import (
  MotionMark12Benchmark,
)
from crossbench.benchmarks.motionmark.motionmark_1_3 import (
  MotionMark13Benchmark,
)
from crossbench.benchmarks.motionmark.motionmark_1_3_1 import (
  MotionMark131Benchmark,
)
from crossbench.benchmarks.motionmark.motionmark_1_3_2 import (
  MotionMark132Benchmark,
)
from crossbench.benchmarks.motionmark.motionmark_2_preview import (
  MotionMark2PreviewBenchmark,
)
from crossbench.benchmarks.motionmark.motionmark_main import (
  MotionMarkMainBenchmark,
)

benchmark_classes = (
  MotionMark10Benchmark,
  MotionMark11Benchmark,
  MotionMark12Benchmark,
  MotionMark13Benchmark,
  MotionMark131Benchmark,
  MotionMark132Benchmark,
  MotionMark2PreviewBenchmark,
  MotionMarkMainBenchmark,
)

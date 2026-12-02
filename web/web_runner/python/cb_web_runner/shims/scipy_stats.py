# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Stand-in for `scipy.stats`, offering Student's t-distribution as `t`.

LoadLine 2 uses it for confidence intervals. A pure-Python version avoids a
41 MB download of scipy and OpenBLAS.
"""

import math

from . import module_stubs


def _beta_continued_fraction(a: float, b: float, x: float) -> float:
  """Evaluates the continued fraction of the incomplete beta function."""
  eps = 3.0e-14
  fpmin = 1.0e-300
  qab = a + b
  qap = a + 1.0
  qam = a - 1.0
  c = 1.0
  d = 1.0 - qab * x / qap
  d = 1.0 / (fpmin if abs(d) < fpmin else d)
  h = d

  def step(aa: float, c_val: float, d_val: float) -> tuple[float, float, float]:
    d_val = 1.0 + aa * d_val
    if abs(d_val) < fpmin:
      d_val = fpmin
    c_val = 1.0 + aa / c_val
    if abs(c_val) < fpmin:
      c_val = fpmin
    d_val = 1.0 / d_val
    return c_val, d_val, d_val * c_val

  for m in range(1, 201):
    m2 = 2 * m
    c, d, delta = step(m * (b - m) * x / ((qam + m2) * (a + m2)), c, d)
    h *= delta
    c, d, delta = step(-(a + m) * (qab + m) * x / ((a + m2) * (qap + m2)), c, d)
    h *= delta
    if abs(delta - 1.0) < eps:
      break
  return h


def _regularized_incomplete_beta(a: float, b: float, x: float) -> float:
  if x <= 0.0:
    return 0.0
  if x >= 1.0:
    return 1.0
  bt = math.exp(
    math.lgamma(a + b)
    - math.lgamma(a)
    - math.lgamma(b)
    + a * math.log(x)
    + b * math.log(1.0 - x)
  )
  if x < (a + 1.0) / (a + b + 2.0):
    return bt * _beta_continued_fraction(a, b, x) / a
  return 1.0 - bt * _beta_continued_fraction(b, a, 1.0 - x) / b


def _normal_quantile_estimate(p: float) -> float:
  """Approximates the standard normal quantile for `p` > 0.5."""
  r = math.sqrt(-2.0 * math.log(1.0 - p))
  numerator = 2.515517 + 0.802853 * r + 0.010328 * r * r
  denominator = 1.0 + 1.432788 * r + 0.189269 * r * r + 0.001308 * r * r * r
  return -(numerator / denominator - r)


class StudentT:
  """The subset of `scipy.stats.t` that Crossbench uses."""

  @staticmethod
  def cdf(x: float, df: float) -> float:
    df = float(df)
    x = float(x)
    if x == 0.0:
      return 0.5
    ib = _regularized_incomplete_beta(0.5 * df, 0.5, df / (df + x * x))
    return 1.0 - 0.5 * ib if x > 0.0 else 0.5 * ib

  @staticmethod
  def sf(x: float, df: float) -> float:
    return 1.0 - StudentT.cdf(x, df)

  @staticmethod
  def ppf(q: float, df: float) -> float:
    """The quantile function, by Newton's method on `cdf`."""
    q = float(q)
    df = float(df)
    if q <= 0.0:
      return float("-inf")
    if q >= 1.0:
      return float("inf")
    if q == 0.5:
      return 0.0
    sign = 1.0 if q > 0.5 else -1.0
    p = q if q > 0.5 else 1.0 - q
    if df == 1.0:
      return sign * math.tan(math.pi * (p - 0.5))
    if df == 2.0:
      return sign * (2.0 * p - 1.0) / math.sqrt(2.0 * p * (1.0 - p))
    z = _normal_quantile_estimate(p)
    x = z + (z**3 + z) / (4.0 * df)
    log_norm = (
      math.lgamma(0.5 * (df + 1.0))
      - 0.5 * math.log(df * math.pi)
      - math.lgamma(0.5 * df)
    )
    for _ in range(30):
      err = StudentT.cdf(x, df) - p
      if abs(err) < 1.0e-13:
        break
      pdf = math.exp(log_norm - 0.5 * (df + 1.0) * math.log(1.0 + (x * x) / df))
      if pdf <= 0.0:
        break
      x -= err / pdf
    return sign * x


def install() -> None:
  module_stubs.register_module("scipy", is_package=True)
  module_stubs.register_module("scipy.stats", t=StudentT())

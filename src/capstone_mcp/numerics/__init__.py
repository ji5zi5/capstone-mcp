# Copyright 2026 Capstone MCP contributors.
"""Deep Numerics Engine: statistics, linear/polynomial regressions, and sparklines."""

from capstone_mcp.numerics.calculus import (
    DerivativeResult,
    ExponentialFitResult,
    IntegralResult,
    PhaseDifferenceResult,
    SinusoidFitResult,
    compare_sinusoid_phase,
    compute_derivative,
    compute_integral,
    fit_exponential_decay,
    fit_sinusoid_series,
)
from capstone_mcp.numerics.regression import (
    LinearRegressionResult,
    PolynomialRegressionResult,
    fit_linear_series,
    fit_polynomial_series,
    fit_weighted_linear_series,
)
from capstone_mcp.numerics.sparklines import (
    render_ascii_sparkline,
    render_svg_sparkline,
)
from capstone_mcp.numerics.spectral import (
    SpectralPeak,
    SpectralResult,
    compute_power_spectrum,
)
from capstone_mcp.numerics.summary import (
    SeriesSummary,
    compute_series_summary,
)

__all__ = [
    "DerivativeResult",
    "ExponentialFitResult",
    "IntegralResult",
    "LinearRegressionResult",
    "PhaseDifferenceResult",
    "PolynomialRegressionResult",
    "SeriesSummary",
    "SinusoidFitResult",
    "SpectralPeak",
    "SpectralResult",
    "compare_sinusoid_phase",
    "compute_derivative",
    "compute_integral",
    "compute_power_spectrum",
    "compute_series_summary",
    "fit_exponential_decay",
    "fit_linear_series",
    "fit_polynomial_series",
    "fit_sinusoid_series",
    "fit_weighted_linear_series",
    "render_ascii_sparkline",
    "render_svg_sparkline",
]

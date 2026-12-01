# Copyright 2026 Capstone MCP contributors.
"""Computation engine for physics statistics, curve fits, and ASCII plots."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from capstone_mcp.data_sources.adapters.capfile import read_saved_run_data
from capstone_mcp.data_sources.adapters.csv_file import read_csv_all_columns
from capstone_mcp.numerics import (
    compute_power_spectrum,
    compute_series_summary,
    fit_exponential_decay,
    fit_linear_series,
)
from capstone_mcp.numerics.regression import strictly_monotonic
from capstone_mcp.recipes.polarization import fit_malus_law
from capstone_mcp.reports.models import (
    DataSummary,
    ErrorAnalysisRow,
    ExperimentMetadata,
    LabReport,
    RegressionSummary,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from capstone_mcp.data_sources.adapters.capfile import SavedRunData
    from capstone_mcp.data_sources.models import DataSeries

# Fundamental physical constants (CODATA 2018 / 2022)
PLANCK_CONSTANT: Final[float] = 6.62607015e-34  # J * s
ELEMENTARY_CHARGE: Final[float] = 1.602176634e-19  # C
SPEED_OF_LIGHT: Final[float] = 2.99792458e8  # m / s
ADIABATIC_INDEX_AIR: Final[float] = 1.40  # dimensionless
STANDARD_GRAVITY: Final[float] = 9.80665  # m / s^2
ELECTRON_MASS: Final[float] = 9.1093837e-31  # kg

MIN_REGRESSION_POINTS: Final[int] = 2
MIN_PHYSICAL_ADIABATIC_GAMMA: Final[float] = 1.0
MIN_PREVIEW_POINTS: Final[int] = 6
DECIMAL_EXPONENT_LOW: Final[float] = 0.01
DECIMAL_EXPONENT_HIGH: Final[float] = 10000.0
DEFAULT_ASCII_WIDTH: Final[int] = 50
DEFAULT_ASCII_HEIGHT: Final[int] = 15
MIN_ASCII_WIDTH: Final[int] = 20
MAX_ASCII_WIDTH: Final[int] = 80
MIN_ASCII_HEIGHT: Final[int] = 8
MAX_ASCII_HEIGHT: Final[int] = 30
AXIS_PADDING_RATIO: Final[float] = 0.05

_PHYSICAL_FIT_AXES: Final = {
    "photoelectric_effect": ("Frequency", "Stopping Voltage"),
    "rlc_resonance": ("Frequency", "Resistor Voltage"),
    "forced_harmonic_oscillation": ("Driver Frequency", "Amplitude"),
    "adiabatic_gas": ("Volume", "Pressure"),
    "slit_diffraction": ("Position", "Light Intensity"),
    "polarization": ("Angle", "Light Intensity"),
    "rc_circuit": ("Time", "Voltage"),
    "wave_resonance": ("Time", "Sound Intensity"),
    "momentum_conservation": ("Time", "Total Momentum"),
    "newton_second_law": ("Acceleration", "Force"),
}

_CATHODE_WORK_FUNCTIONS_EV: Final[dict[str, float]] = {
    "cs": 2.14,
    "cesium": 2.14,
    "k": 2.30,
    "potassium": 2.30,
    "na": 2.28,
    "sodium": 2.28,
    "li": 2.90,
    "lithium": 2.90,
    "ca": 2.87,
    "calcium": 2.87,
    "mg": 3.66,
    "magnesium": 3.66,
    "al": 4.28,
    "aluminum": 4.28,
    "aluminium": 4.28,
    "zn": 4.33,
    "zinc": 4.33,
    "cu": 4.65,
    "copper": 4.65,
    "ag": 4.26,
    "silver": 4.26,
    "au": 5.10,
    "gold": 5.10,
}

_DEMO_WORK_FUNCTION_EV: Final[float] = 1.85
_DEMO_RLC_F0_HZ: Final[float] = 175.8
_DEMO_RC_TAU_S: Final[float] = 0.5
_DEFAULT_SOUND_SPEED_M_S: Final[float] = 343.0
_PARABOLIC_EPSILON: Final[float] = 1e-12
_PARABOLIC_MAX_SHIFT: Final[float] = 0.5
_PARABOLIC_SPACING_TOL: Final[float] = 1e-2

PASCO_RADIAN_UNIT_ID: Final[str] = "2560"


def _require_finite(values: Sequence[float]) -> None:
    try:
        finite = all(math.isfinite(value) for value in values)
    except OverflowError as exc:
        msg = "Report values exceed the floating-point range."
        raise ValueError(msg) from exc
    if not finite:
        msg = "Report data and derived values must be finite."
        raise ValueError(msg)


def compute_data_summary(
    values: Sequence[float],
    variable_name: str,
    unit: str = "",
) -> DataSummary:
    """Calculate descriptive statistics for an array of measured values."""
    if not values:
        return DataSummary(
            variable_name=variable_name,
            unit=unit,
            count=0,
            mean=0.0,
            std_dev=None,
            min=0.0,
            max=0.0,
            peak_value=0.0,
            samples_preview=[],
        )

    _require_finite(values)
    summary = compute_series_summary(values)
    finite = (float(v) for v in values if math.isfinite(v))
    preview = list(islice(finite, MIN_PREVIEW_POINTS))

    return DataSummary(
        variable_name=variable_name,
        unit=unit,
        count=summary.count,
        mean=summary.mean,
        std_dev=summary.std_dev if summary.count > 1 else None,
        min=summary.min_val,
        max=summary.max_val,
        peak_value=summary.peak_val,
        samples_preview=preview,
    )


def _format_coeff(val: float) -> str:
    if val == 0.0:
        return "0.0"
    abs_v = abs(val)
    if abs_v < DECIMAL_EXPONENT_LOW or abs_v >= DECIMAL_EXPONENT_HIGH:
        return f"{val:.3e}"
    return f"{val:.4f}"


def compute_linear_regression(
    x: Sequence[float],
    y: Sequence[float],
    *,
    variable_names: tuple[str, str] = ("x", "y"),
    units: tuple[str, str] = ("", ""),
) -> RegressionSummary:
    """Perform ordinary least squares (OLS) linear fit and compute errors."""
    if len(x) != len(y):
        msg = f"x and y must have the same length (got {len(x)} and {len(y)})"
        raise ValueError(msg)
    if len(x) < MIN_REGRESSION_POINTS:
        msg = (
            f"At least {MIN_REGRESSION_POINTS} points required for linear "
            f"regression (got {len(x)})"
        )
        raise ValueError(msg)

    _require_finite(x)
    _require_finite(y)
    fit = fit_linear_series(x, y)
    slope = fit.slope
    intercept = fit.intercept
    r_squared = fit.r_squared

    x_var, y_var = variable_names
    x_unit, y_unit = units
    slope_str = _format_coeff(slope)
    if intercept >= 0:
        eq_str = f"{y_var} = {slope_str} * {x_var} + {_format_coeff(intercept)}"
    else:
        eq_str = (
            f"{y_var} = {slope_str} * {x_var} - {_format_coeff(abs(intercept))}"
        )

    return RegressionSummary(
        model_name="Linear Fit (y = mx + b)",
        slope=slope,
        intercept=intercept,
        r_squared=r_squared,
        slope_error=fit.std_err_slope,
        intercept_error=fit.std_err_intercept,
        equation=eq_str,
        x_variable=x_var,
        y_variable=y_var,
        x_unit=x_unit,
        y_unit=y_unit,
    )


def compute_error_analysis(
    accepted_value: float,
    experimental_value: float,
    parameter_name: str,
    symbol: str = "",
    unit: str = "",
) -> ErrorAnalysisRow:
    """Calculate error against accepted physical constant."""
    _require_finite((accepted_value, experimental_value))
    absolute_error = abs(experimental_value - accepted_value)
    if accepted_value != 0.0:
        relative_error_percent = (absolute_error / abs(accepted_value)) * 100.0
    else:
        relative_error_percent = 0.0

    _require_finite((absolute_error, relative_error_percent))
    return ErrorAnalysisRow(
        parameter_name=parameter_name,
        symbol=symbol,
        accepted_value=accepted_value,
        experimental_value=experimental_value,
        unit=unit,
        absolute_error=absolute_error,
        relative_error_percent=relative_error_percent,
    )


def _plot_bounds(
    x: Sequence[float],
    y: Sequence[float],
    fit: tuple[float, float] | None,
) -> tuple[float, float, float, float]:
    min_x, max_x = min(x), max(x)
    min_y, max_y = min(y), max(y)

    if fit is not None:
        slope, intercept = fit
        y_fit_start = slope * min_x + intercept
        y_fit_end = slope * max_x + intercept
        min_y = min(min_y, y_fit_start, y_fit_end)
        max_y = max(max_y, y_fit_start, y_fit_end)

    span_x = max_x - min_x
    span_y = max_y - min_y

    pad_x = span_x * AXIS_PADDING_RATIO if span_x > 0 else 1.0
    pad_y = span_y * AXIS_PADDING_RATIO if span_y > 0 else 1.0

    return (min_x - pad_x, max_x + pad_x, min_y - pad_y, max_y + pad_y)


def _draw_canvas(
    x: Sequence[float],
    y: Sequence[float],
    bounds: tuple[float, float, float, float],
    grid_dim: tuple[int, int],
    fit: tuple[float, float] | None,
) -> list[list[str]]:
    x_lo, x_hi, y_lo, y_hi = bounds
    grid_w, grid_h = grid_dim
    canvas = [[" " for _ in range(grid_w)] for _ in range(grid_h)]

    if fit is not None and (x_hi - x_lo) > 0 and (y_hi - y_lo) > 0:
        slope, intercept = fit
        for col in range(grid_w):
            cur_x = x_lo + (col / (grid_w - 1)) * (x_hi - x_lo)
            cur_y = slope * cur_x + intercept
            _require_finite((cur_y, cur_y - y_lo))
            row = round((grid_h - 1) * (1.0 - (cur_y - y_lo) / (y_hi - y_lo)))
            if 0 <= row < grid_h:
                canvas[row][col] = "·"

    if (x_hi - x_lo) > 0 and (y_hi - y_lo) > 0:
        for px, py in zip(x, y, strict=True):
            col = round((grid_w - 1) * ((px - x_lo) / (x_hi - x_lo)))
            row = round((grid_h - 1) * (1.0 - (py - y_lo) / (y_hi - y_lo)))
            if 0 <= row < grid_h and 0 <= col < grid_w:
                canvas[row][col] = "*"

    return canvas


def generate_ascii_plot(
    x: Sequence[float],
    y: Sequence[float],
    *,
    fit: tuple[float, float] | None = None,
    size: tuple[int, int] = (DEFAULT_ASCII_WIDTH, DEFAULT_ASCII_HEIGHT),
    labels: tuple[str, str] = ("x", "y"),
) -> str:
    """Render an ASCII scatter plot with optional linear regression line."""
    if not x or not y or len(x) != len(y):
        return "[Insufficient data for ASCII plot]"

    _require_finite(x)
    _require_finite(y)
    if fit is not None:
        _require_finite(fit)
    bounds = _plot_bounds(x, y, fit)
    _require_finite(bounds)
    _require_finite((bounds[1] - bounds[0], bounds[3] - bounds[2]))
    x_lo, x_hi, y_lo, y_hi = bounds
    width, height = size
    x_label, y_label = labels

    grid_w = max(MIN_ASCII_WIDTH, min(MAX_ASCII_WIDTH, width))
    grid_h = max(MIN_ASCII_HEIGHT, min(MAX_ASCII_HEIGHT, height))

    canvas = _draw_canvas(x, y, bounds, (grid_w, grid_h), fit)

    lines: list[str] = [f"[{y_label}]"]
    for r in range(grid_h):
        y_val = y_hi - (r / (grid_h - 1)) * (y_hi - y_lo)
        if r in (0, grid_h // 2, grid_h - 1):
            tick = f"{y_val:8.2e} | "
        else:
            tick = "         | "
        lines.append(tick + "".join(canvas[r]))

    lines.append("         +-" + "-" * grid_w)
    lines.append(
        f"          {x_lo:<10.2e}"
        + " " * max(0, grid_w - 24)
        + f"{x_hi:>10.2e}",
    )
    lines.append(" " * (grid_w // 2 + 5) + f"[{x_label}]")

    return "\n".join(lines)


def _load_csv_data(path: Path) -> dict[str, list[float]]:
    return read_csv_all_columns(path)


def _load_json_data(path: Path) -> dict[str, list[float]]:
    return _load_json_string(path.read_text(encoding="utf-8"))


def _load_json_string(text: str) -> dict[str, list[float]]:
    loaded = json.loads(text)
    if not isinstance(loaded, dict):
        msg = "Report JSON must be an object mapping names to numeric arrays."
        raise ValueError(msg)  # noqa: TRY004 - malformed JSON data, not a caller type
    series: dict[str, list[float]] = {}
    for key, values in loaded.items():
        if not isinstance(values, list) or not all(
            isinstance(value, (int, float)) and not isinstance(value, bool)
            for value in values
        ):
            msg = f"Report series {key!r} must contain only numeric samples."
            raise ValueError(msg)
        try:
            numbers = [float(value) for value in values]
        except OverflowError as exc:
            msg = f"Report series {key!r} exceeds the floating-point range."
            raise ValueError(msg) from exc
        _require_finite(numbers)
        series[key] = numbers
    return series


def _load_data_from_file_or_string(
    file_path_or_run: str | None,
) -> tuple[dict[str, list[float]], dict[str, str]]:
    """Parse numeric series and channel metadata from a path, JSON, or CSV."""
    if not file_path_or_run:
        return {}, {}

    if file_path_or_run.lstrip().startswith(("{", "[")):
        return _load_json_string(file_path_or_run), {}

    # Strict check for file paths
    is_path_like = (
        any(
            file_path_or_run.lower().endswith(ext)
            for ext in [".cap", ".csv", ".tsv", ".json"]
        )
        or "/" in file_path_or_run
        or "\\" in file_path_or_run
    )

    path = Path(file_path_or_run)
    if is_path_like and not path.exists():
        msg = f"Experiment data file does not exist: {file_path_or_run}"
        raise FileNotFoundError(msg)

    if path.is_file():
        suffix = path.suffix.lower()
        if suffix in [".csv", ".tsv"]:
            return _load_csv_data(path), {}
        if suffix == ".json":
            return _load_json_data(path), {}

    return {}, {}


_CANONICAL_EXPERIMENT_METADATA: Final[
    dict[
        str,
        tuple[str, str, list[str], str, list[str], dict[str, str], list[str]],
    ]
] = {
    "photoelectric_effect": (
        "Photoelectric Effect & Planck Constant Measurement",
        "Quantum Physics & Modern Optics",
        ["Mercury Lamp", "Photodiode Aperture", "Optical Filters", "Variable DC Bias"],
        "Verification of the Einstein photoelectric equation: K_max = h*nu - Phi.",
        ["K_max = e * V_stop = h * nu - Phi"],
        {"Signal Generator": "Off", "Sensor 1": "Stopping Potential Electrometer"},
        [
            "How do experimental uncertainties influence derived physical constants?",
            "What systematic physical effects cause deviations from ideal theory?",
        ],
    ),
    "rlc_resonance": (
        "LRC Series Circuit Resonance & Impedance Analysis",
        "Electromagnetism & AC Circuit Theory",
        [
            "PASCO 850 Universal Interface",
            "RLC Circuit Board",
            "Voltage Probe",
            "Current Sensor",
        ],
        (
            "Measurement of resonant frequency, quality factor, and phase shift "
            "in an LRC circuit."
        ),
        ["f_0 = 1 / (2*pi*sqrt(L*C))", "Q = omega_0 * L / R"],
        {
            "Signal Generator": "Sine wave 10Hz-1kHz",
            "Sensor 1": "Output Voltage",
            "Sensor 2": "Current",
        },
        [
            (
                "How does the experimentally determined resonant frequency compare to "
                "the theoretical LC value?"
            ),
            "What determines the sharpness (quality factor Q) of the resonance peak?",
        ],
    ),
    "forced_harmonic_oscillation": (
        "Driven Damped Harmonic Oscillation & Resonance",
        "Classical Mechanics",
        ["Mechanical Driver", "Spring & Cart", "Motion Sensor", "Force Sensor"],
        "Analysis of amplitude response and phase lag across driving frequencies.",
        ["A(omega) = F_0 / sqrt(m^2*(omega_0^2 - omega^2)^2 + b^2*omega^2)"],
        {
            "Signal Generator": "0.1 - 2.0 Hz Sine Wave",
            "Sensor 1": "Position",
            "Sensor 2": "Force",
        },
        [
            "How does damping ratio change the resonant peak position?",
            "What is the phase difference between driver and oscillator at resonance?",
        ],
    ),
    "adiabatic_gas": (
        "Adiabatic Gas Law & Thermodynamic Cycle Work",
        "Thermodynamics",
        [
            "Adiabatic Gas Apparatus",
            "Pressure Sensor",
            "Temperature Sensor",
            "Volume Encoder",
        ],
        "Verification of P*V^gamma = constant for monoatomic and diatomic gases.",
        ["P * V^gamma = C", "W = delta(U) = n * C_v * delta(T)"],
        {
            "Sensor 1": "Pressure",
            "Sensor 2": "Volume",
            "Sensor 3": "Temperature",
        },
        [
            "How does the empirical gamma compare to theoretical 7/5 for air?",
            "Was the compression process strictly reversible and adiabatic?",
        ],
    ),
    "slit_diffraction": (
        "Fraunhofer Slit Diffraction Measurement",
        "Wave Optics",
        [
            "Red Diode Laser (650 nm)",
            "Single & Double Slit Disk",
            "Linear Position Sensor",
            "Light Sensor",
        ],
        "Intensity distribution of single slit and double slit diffraction patterns.",
        [
            "I(theta) = I_0 * (sin(beta)/beta)^2",
            "beta = (pi * a / lambda) * sin(theta)",
        ],
        {
            "Sensor 1": "High Sensitivity Light Sensor",
            "Sensor 2": "Rotary/Linear Motion",
        },
        [
            "How does slit width affect the central diffraction maximum width?",
            (
                "How do single-slit diffraction envelopes modulate double-slit "
                "interference fringes?"
            ),
        ],
    ),
    "polarization": (
        "Malus's Law Optical Polarization Measurement",
        "Optics",
        [
            "Rotary Motion / Angle Sensor",
            "High Sensitivity Light Sensor",
            "Polarizer & Analyzer Pair",
        ],
        "Verification of I(theta) = I_bg + I_max * cos^2(theta - theta_0).",
        [
            "I(theta) = I_bg + I_max * cos^2(theta - theta_0)",
            "cos^2(theta - theta_0) = 1/2 + (1/2) * cos(2*(theta - theta_0))",
        ],
        {
            "Sensor 1": "Light Intensity",
            "Sensor 2": "Analyzer Angle",
        },
        [
            "How closely does transmitted intensity follow cos^2(theta - theta_0)?",
            "What optical alignment or stray light accounts for background I_bg?",
        ],
    ),
    "rc_circuit": (
        "RC Circuit Transient & Time Constant Measurement",
        "Electromagnetism & AC/DC Circuits",
        ["PASCO 850/550 Interface", "Resistor & Capacitor Board", "Voltage Sensor"],
        "Exponential voltage charging and discharging verification for tau = R*C.",
        ["V(t) = V_0 * exp(-t / tau)", "V(t) = V_max * (1 - exp(-t / tau))"],
        {"Sensor 1": "Voltage"},
        [
            "How closely does the fitted time constant tau match R*C?",
            "What circuit impedance or capacitor leakage effects shift tau?",
        ],
    ),
    "wave_resonance": (
        "Acoustic & Air-Column Standing Wave Resonance",
        "Waves & Acoustics",
        ["Resonance Tube", "Speaker / Signal Generator", "Sound Sensor"],
        "Measurement of standing wave harmonics and determination of sound speed.",
        ["f_n = n * v / (2*L) (open)", "f_n = (2n-1) * v / (4*L) (closed)"],
        {"Sensor 1": "Sound Intensity / Voltage"},
        [
            "Do observed peak ratios follow open or closed pipe harmonics?",
            "How does ambient temperature affect the speed of sound?",
        ],
    ),
    "momentum_conservation": (
        "Linear Momentum & Kinetic Energy Conservation",
        "Classical Mechanics",
        ["Dynamics Track", "Two Smart Carts", "Magnetic / Velcro Bumpers"],
        "Comparison of total momentum and kinetic energy before and after collisions.",
        ["P_total = m1*v1 + m2*v2", "K_total = 0.5*m1*v1^2 + 0.5*m2*v2^2"],
        {"Sensor 1": "Cart 1 Velocity", "Sensor 2": "Cart 2 Velocity"},
        [
            "Why is total linear momentum conserved across impacts?",
            "Where is lost kinetic energy dissipated in inelastic collisions?",
        ],
    ),
    "newton_second_law": (
        "Newton's Second Law & Constant Acceleration",
        "Classical Mechanics",
        ["Dynamics Track", "Smart Cart", "Force Sensor", "Hanging Mass"],
        "Verification of net force F = m*a and quadratic kinematics x(t).",
        ["F_net = m * a", "x(t) = x_0 + v_0*t + 0.5*a*t^2"],
        {"Sensor 1": "Force", "Sensor 2": "Position / Acceleration"},
        [
            "What physical effect explains the non-zero Force intercept at a = 0?",
            "How does hanging mass affect total accelerating inertia?",
        ],
    ),
}


def _get_curriculum_info(
    experiment_id: str,
) -> tuple[str, str, list[str], str, list[str], dict[str, str], list[str]]:
    """Retrieve title, domain, apparatus, theory, and discussion questions."""
    if experiment_id in _CANONICAL_EXPERIMENT_METADATA:
        return _CANONICAL_EXPERIMENT_METADATA[experiment_id]

    title = f"Physics Experiment: {experiment_id}"
    return (
        title,
        "Physics Laboratory",
        ["PASCO 850 Universal Interface", "Sensors and Lab Apparatus"],
        (
            "Automated experimental measurement and verification of theoretical "
            "physics relations."
        ),
        [],
        {},
        [
            "How do experimental uncertainties influence derived physical constants?",
            "What systematic physical effects cause deviations from ideal theory?",
        ],
    )


def _sample_photoelectric() -> dict[str, list[float]]:
    freqs = [8.214e14, 7.402e14, 6.876e14, 5.490e14, 5.196e14]
    h_over_e = PLANCK_CONSTANT / ELEMENTARY_CHARGE
    voltages = [h_over_e * f - _DEMO_WORK_FUNCTION_EV for f in freqs]
    return {"Frequency": freqs, "Stopping Voltage": voltages}


def _sample_rlc() -> dict[str, list[float]]:
    frequencies = [50.0, 100.0, 150.0, 175.0, 200.0, 250.0, 300.0, 400.0, 500.0]
    q_factor = 3.5
    voltages = [
        1.0
        / math.sqrt(
            1.0
            + (q_factor * ((f / _DEMO_RLC_F0_HZ) - (_DEMO_RLC_F0_HZ / f))) ** 2,
        )
        for f in frequencies
    ]
    return {"Frequency": frequencies, "Resistor Voltage": voltages}


def _sample_adiabatic() -> dict[str, list[float]]:
    volumes = [100.0, 90.0, 80.0, 70.0, 60.0, 50.0]
    return {
        "Volume": volumes,
        "Pressure": [101.3 * ((100.0 / v) ** 1.40) for v in volumes],
    }


def _sample_polarization() -> dict[str, list[float]]:
    angles = [0.0, 15.0, 30.0, 45.0, 60.0, 75.0, 90.0, 120.0, 150.0, 180.0]
    return {
        "Angle": angles,
        "Light Intensity": [
            100.0 * (math.cos(math.radians(a - 15.0)) ** 2) + 2.0 for a in angles
        ],
    }


def _sample_wave_resonance() -> dict[str, list[float]]:
    times = [i / 2000.0 for i in range(128)]
    return {
        "Time": times,
        "Sound Intensity": [
            math.sin(2.0 * math.pi * 215.0 * t)
            + 0.45 * math.sin(2.0 * math.pi * 430.0 * t)
            for t in times
        ],
    }


def _canonical_fallback_series(experiment_id: str) -> dict[str, list[float]]:
    static_samples: dict[str, dict[str, list[float]]] = {
        "forced_harmonic_oscillation": {
            "Driver Frequency": [0.5, 0.8, 1.0, 1.1, 1.2, 1.3, 1.5, 1.8],
            "Amplitude": [0.02, 0.05, 0.12, 0.28, 0.15, 0.09, 0.04, 0.02],
        },
        "slit_diffraction": {
            "Position": [-0.04, -0.03, -0.02, -0.01, 0.0, 0.01, 0.02, 0.03, 0.04],
            "Light Intensity": [0.05, 0.15, 0.35, 0.80, 1.0, 0.80, 0.35, 0.15, 0.05],
        },
        "rc_circuit": {
            "Time": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0, 1.2, 1.5],
            "Voltage": [
                5.0 * math.exp(-t / _DEMO_RC_TAU_S)
                for t in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0, 1.2, 1.5)
            ],
        },
        "momentum_conservation": {
            "Time": [0.0, 0.2, 0.4, 0.6, 0.8, 1.0],
            "Total Momentum": [0.60, 0.60, 0.59, 0.59, 0.58, 0.58],
        },
        "newton_second_law": {
            "Acceleration": [0.5, 1.0, 1.5, 2.0, 2.5, 3.0],
            "Force": [0.5 * a + 0.02 for a in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0)],
        },
    }
    builders = {
        "photoelectric_effect": _sample_photoelectric,
        "rlc_resonance": _sample_rlc,
        "adiabatic_gas": _sample_adiabatic,
        "polarization": _sample_polarization,
        "wave_resonance": _sample_wave_resonance,
    }
    if experiment_id in builders:
        return builders[experiment_id]()
    if experiment_id in static_samples:
        return dict(static_samples[experiment_id])
    return {"x": [1.0, 2.0, 3.0, 4.0, 5.0], "y": [2.0, 4.0, 6.0, 8.0, 10.0]}


def _positive_param(params: dict[str, Any] | None, *keys: str) -> float | None:
    if not params:
        return None
    for key in keys:
        raw = params.get(key)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            val = float(raw)
            if math.isfinite(val) and val > 0:
                return val
    return None


def _parabolic_peak_x(x_vals: list[float], y_vals: list[float]) -> float:
    max_idx = y_vals.index(max(y_vals))
    if 0 < max_idx < len(x_vals) - 1:
        x0, x1, x2 = x_vals[max_idx - 1], x_vals[max_idx], x_vals[max_idx + 1]
        y0, y1, y2 = y_vals[max_idx - 1], y_vals[max_idx], y_vals[max_idx + 1]
        if (
            x0 < x1 < x2
            and math.isclose(x1 - x0, x2 - x1, rel_tol=_PARABOLIC_SPACING_TOL)
        ):
            denom = y0 - 2.0 * y1 + y2
            if abs(denom) > _PARABOLIC_EPSILON:
                shift = _PARABOLIC_MAX_SHIFT * (y0 - y2) / denom
                if -_PARABOLIC_MAX_SHIFT <= shift <= _PARABOLIC_MAX_SHIFT:
                    return x1 + shift * (x2 - x1)
    return x_vals[max_idx]


def _resolve_photoelectric_work_function(
    params: dict[str, Any] | None,
    *,
    is_sample: bool,
) -> tuple[float | None, str]:
    explicit = _positive_param(params, "work_function_ev")
    if explicit is not None:
        return explicit, "Cathode Work Function (phi)"
    material = (params or {}).get("cathode_material")
    if isinstance(material, str):
        phi = _CATHODE_WORK_FUNCTIONS_EV.get(material.strip().lower())
        if phi is not None:
            return phi, f"Cathode Work Function ({material.strip()}, phi)"
    if is_sample:
        return _DEMO_WORK_FUNCTION_EV, "Cathode Work Function (phi)"
    return None, ""


def _resolve_rlc_target(
    params: dict[str, Any] | None,
    *,
    is_sample: bool,
) -> tuple[float, str, float | None]:
    inductance = _positive_param(params, "inductance_h", "L")
    capacitance = _positive_param(params, "capacitance_f", "C")
    resistance = _positive_param(params, "resistance_ohm", "R")
    if inductance is not None and capacitance is not None:
        f0 = 1.0 / (2.0 * math.pi * math.sqrt(inductance * capacitance))
        q_th = (
            (1.0 / resistance) * math.sqrt(inductance / capacitance)
            if resistance is not None
            else None
        )
        return f0, "Resonant Frequency (f_0)", q_th
    explicit_f0 = _positive_param(params, "theoretical_f0_hz", "f0_hz")
    if explicit_f0 is not None:
        return explicit_f0, "Resonant Frequency (f_0)", None
    if is_sample:
        return _DEMO_RLC_F0_HZ, "Resonant Frequency (f_0)", None
    return _DEMO_RLC_F0_HZ, "Resonant Frequency (f_0, default ref)", None


def _analyze_constants(
    experiment_id: str,
    xy_pair: tuple[list[float], list[float]],
    regression: RegressionSummary,
    experiment_params: dict[str, Any] | None = None,
    *,
    is_sample: bool = False,
) -> list[ErrorAnalysisRow]:
    x_vals, y_vals = xy_pair
    error_analysis: list[ErrorAnalysisRow] = []
    if experiment_id == "photoelectric_effect":
        exp_h = regression.slope * ELEMENTARY_CHARGE
        error_analysis.append(
            compute_error_analysis(
                accepted_value=PLANCK_CONSTANT,
                experimental_value=exp_h,
                parameter_name="Planck's Constant (h)",
                symbol="h",
                unit="J*s",
            ),
        )
        phi_th, phi_label = _resolve_photoelectric_work_function(
            experiment_params, is_sample=is_sample,
        )
        if phi_th is not None:
            error_analysis.append(
                compute_error_analysis(
                    accepted_value=phi_th,
                    experimental_value=-regression.intercept,
                    parameter_name=phi_label,
                    symbol="phi",
                    unit="eV",
                ),
            )
    elif experiment_id == "rlc_resonance":
        peak_freq = _parabolic_peak_x(x_vals, y_vals)
        f0_th, f0_label, _q_th = _resolve_rlc_target(
            experiment_params, is_sample=is_sample,
        )
        error_analysis.append(
            compute_error_analysis(
                accepted_value=f0_th,
                experimental_value=peak_freq,
                parameter_name=f0_label,
                symbol="f_0",
                unit="Hz",
            ),
        )
    elif experiment_id == "newton_second_law":
        mass_th = _positive_param(experiment_params, "total_mass_kg", "mass_kg")
        if mass_th is not None:
            error_analysis.append(
                compute_error_analysis(
                    accepted_value=mass_th,
                    experimental_value=regression.slope,
                    parameter_name="Accelerating Mass (m)",
                    symbol="m",
                    unit="kg",
                ),
            )
    elif experiment_id == "forced_harmonic_oscillation":
        k_val = _positive_param(experiment_params, "spring_constant_n_m", "k")
        m_val = _positive_param(experiment_params, "mass_kg", "m")
        if k_val is not None and m_val is not None:
            f0_th = math.sqrt(k_val / m_val) / (2.0 * math.pi)
            error_analysis.append(
                compute_error_analysis(
                    accepted_value=f0_th,
                    experimental_value=_parabolic_peak_x(x_vals, y_vals),
                    parameter_name="Natural Frequency (f_0)",
                    symbol="f_0",
                    unit="Hz",
                ),
            )
    return error_analysis


def _fit_adiabatic(
    x_vals: list[float],
    y_vals: list[float],
    *,
    experiment_params: dict[str, Any] | None = None,
) -> tuple[RegressionSummary | None, list[ErrorAnalysisRow], str]:
    if not all(math.isfinite(v) and v > 0 for v in (*x_vals, *y_vals)):
        msg = "Adiabatic fitting requires finite positive volume and absolute pressure."
        raise ValueError(msg)
    if not strictly_monotonic(x_vals):
        return None, [], ""
    ln_v = [math.log(v) for v in x_vals]
    ln_p = [math.log(p) for p in y_vals]
    reg = compute_linear_regression(
        ln_v,
        ln_p,
        variable_names=("ln(V)", "ln(P)"),
    )
    exp_gamma = -reg.slope
    if exp_gamma < MIN_PHYSICAL_ADIABATIC_GAMMA:
        msg = (
            f"Fitted adiabatic index gamma={exp_gamma:.4f} violates "
            f"thermodynamic stability (gamma >= {MIN_PHYSICAL_ADIABATIC_GAMMA:.1f})."
        )
        raise ValueError(msg)
    gamma_th = _positive_param(experiment_params, "gamma_theory") or ADIABATIC_INDEX_AIR
    errs = [
        compute_error_analysis(
            accepted_value=gamma_th,
            experimental_value=exp_gamma,
            parameter_name="Adiabatic Index (gamma)",
            symbol="gamma",
            unit="",
        ),
    ]
    plot = generate_ascii_plot(
        ln_v,
        ln_p,
        fit=(reg.slope, reg.intercept),
        labels=("ln(V)", "ln(P)"),
    )
    return reg, errs, plot


def _fit_polarization(
    x_vals: list[float],
    y_vals: list[float],
    *,
    x_unit: str = "",
) -> tuple[RegressionSummary, list[ErrorAnalysisRow], str]:
    angles_deg = (
        [math.degrees(val) for val in x_vals]
        if x_unit == PASCO_RADIAN_UNIT_ID
        else x_vals
    )
    fit = fit_malus_law(angles_deg, y_vals)
    theta0 = fit["axis_offset_deg"]
    i_max = fit["max_intensity"]
    i_bg = fit["background_intensity"]
    basis_x = [math.cos(math.radians(angle - theta0)) ** 2 for angle in angles_deg]
    sign = "+" if i_bg >= 0 else "-"
    reg = RegressionSummary(
        model_name="Malus's Law Fit (I = I_bg + I_max * cos^2(theta - theta_0))",
        slope=i_max,
        intercept=i_bg,
        r_squared=fit["r_squared"],
        equation=(
            f"I(theta) = {i_max:.3f} * cos^2(theta - {theta0:.2f} deg) "
            f"{sign} {abs(i_bg):.3f}"
        ),
        x_variable="cos^2(theta - theta_0)",
        y_variable="Light Intensity",
        x_unit="dimensionless",
        y_unit="V",
    )
    plot = generate_ascii_plot(
        basis_x,
        y_vals,
        fit=(i_max, i_bg),
        labels=("cos^2(theta - theta_0)", "Light Intensity"),
    )
    return reg, [], plot


def _fit_rc_circuit(
    x_vals: list[float],
    y_vals: list[float],
    *,
    experiment_params: dict[str, Any] | None = None,
    is_sample: bool = False,
) -> tuple[RegressionSummary, list[ErrorAnalysisRow], str]:
    with_offset = y_vals[-1] > y_vals[0] or min(y_vals) <= 0.0
    exp_fit = fit_exponential_decay(x_vals, y_vals, with_offset=with_offset)
    tau_str = f"{exp_fit.tau:.4f} s" if exp_fit.tau is not None else "n/a"
    sign = "+" if exp_fit.amplitude_at_start >= 0 else "-"
    reg = RegressionSummary(
        model_name="RC Exponential Fit (V = V_offset + A * exp(-t / tau))",
        slope=exp_fit.rate,
        intercept=exp_fit.offset,
        r_squared=exp_fit.r_squared,
        equation=(
            f"V(t) = {exp_fit.offset:.3f} {sign} {abs(exp_fit.amplitude_at_start):.3f}"
            f" * exp({exp_fit.rate:.4f}*(t - {exp_fit.x_start:.3f}))  [tau={tau_str}]"
        ),
        x_variable="Time",
        y_variable="Voltage",
        x_unit="s",
        y_unit="V",
    )
    plot = generate_ascii_plot(
        x_vals,
        y_vals,
        fit=None,
        labels=("Time", "Voltage"),
    )
    errs: list[ErrorAnalysisRow] = []
    if exp_fit.tau is not None:
        r_val = _positive_param(experiment_params, "resistance_ohm", "R")
        c_val = _positive_param(experiment_params, "capacitance_f", "C")
        tau_th = (
            r_val * c_val
            if r_val is not None and c_val is not None
            else _positive_param(experiment_params, "theoretical_tau_s", "tau_s")
            or (_DEMO_RC_TAU_S if is_sample else None)
        )
        if tau_th is not None:
            errs.append(
                compute_error_analysis(
                    accepted_value=tau_th,
                    experimental_value=exp_fit.tau,
                    parameter_name="RC Time Constant (tau)",
                    symbol="tau",
                    unit="s",
                ),
            )
    return reg, errs, plot


def _fit_wave_resonance(
    x_vals: list[float],
    y_vals: list[float],
    *,
    experiment_params: dict[str, Any] | None = None,
) -> tuple[RegressionSummary, list[ErrorAnalysisRow], str]:
    spectrum = compute_power_spectrum(x_vals, y_vals, remove_dc=True)
    peak = spectrum.peaks[0] if spectrum.peaks else None
    freq_hz = peak.frequency_hz if peak is not None else 0.0
    amp = peak.amplitude if peak is not None else 0.0
    reg = RegressionSummary(
        model_name="FFT Standing Wave Harmonic Analysis",
        slope=freq_hz,
        intercept=amp,
        r_squared=None,
        equation=(
            f"Dominant frequency f_1 = {freq_hz:.3f} Hz "
            f"(peak amplitude = {amp:.4g})"
        ),
        x_variable="Time",
        y_variable="Sound Intensity",
        x_unit="s",
        y_unit="",
    )
    plot = generate_ascii_plot(
        x_vals,
        y_vals,
        fit=None,
        labels=("Time", "Sound Intensity"),
    )
    errs: list[ErrorAnalysisRow] = []
    pipe_len = _positive_param(experiment_params, "pipe_length_m", "length_m")
    if pipe_len is not None and freq_hz > 0:
        sound_speed = (
            _positive_param(experiment_params, "speed_of_sound_m_s")
            or _DEFAULT_SOUND_SPEED_M_S
        )
        open_ended = bool((experiment_params or {}).get("open_ended", True))
        divisor = 2.0 * pipe_len if open_ended else 4.0 * pipe_len
        f_th = sound_speed / divisor
        errs.append(
            compute_error_analysis(
                accepted_value=f_th,
                experimental_value=freq_hz,
                parameter_name="Fundamental Standing Frequency (f_1)",
                symbol="f_1",
                unit="Hz",
            ),
        )
    return reg, errs, plot


def _fit_general(  # noqa: PLR0913
    experiment_id: str,
    xy_pair: tuple[list[float], list[float]],
    variables: tuple[str, str],
    units: tuple[str, str],
    experiment_params: dict[str, Any] | None = None,
    *,
    is_sample: bool = False,
) -> tuple[RegressionSummary, list[ErrorAnalysisRow], str]:
    x_vals, y_vals = xy_pair
    reg = compute_linear_regression(
        x_vals,
        y_vals,
        variable_names=variables,
        units=units,
    )
    plot = generate_ascii_plot(
        x_vals,
        y_vals,
        fit=(reg.slope, reg.intercept),
        labels=variables,
    )
    errs = _analyze_constants(
        experiment_id,
        (x_vals, y_vals),
        reg,
        experiment_params,
        is_sample=is_sample,
    )
    return reg, errs, plot


def _extract_finite_xy(
    active_series: dict[str, list[float]],
) -> tuple[str, str, list[float], list[float]] | None:
    series_keys = list(active_series.keys())
    if len(series_keys) < MIN_REGRESSION_POINTS:
        return None
    x_key, y_key = series_keys[0], series_keys[1]
    raw_x, raw_y = active_series[x_key], active_series[y_key]
    if len(raw_x) != len(raw_y):
        return None
    paired = [
        (x, y)
        for x, y in zip(raw_x, raw_y, strict=True)
        if math.isfinite(x) and math.isfinite(y)
    ]
    if len(paired) < MIN_REGRESSION_POINTS:
        return None
    x_vals, y_vals = [p[0] for p in paired], [p[1] for p in paired]
    if min(x_vals) == max(x_vals):
        return None
    return x_key, y_key, x_vals, y_vals


def _compute_fit(  # noqa: PLR0913
    experiment_id: str,
    active_series: dict[str, list[float]],
    units_map: dict[str, str],
    *,
    raw_units_map: dict[str, str] | None = None,
    experiment_params: dict[str, Any] | None = None,
    is_sample: bool = False,
) -> tuple[RegressionSummary | None, list[ErrorAnalysisRow], str]:
    extracted = _extract_finite_xy(active_series)
    if extracted is None:
        return None, [], ""
    x_key, y_key, x_vals, y_vals = extracted

    if experiment_id == "adiabatic_gas":
        return _fit_adiabatic(
            x_vals, y_vals, experiment_params=experiment_params,
        )
    if experiment_id == "polarization":
        x_unit = (raw_units_map or {}).get(x_key, "")
        return _fit_polarization(x_vals, y_vals, x_unit=x_unit)
    if experiment_id == "rc_circuit":
        return _fit_rc_circuit(
            x_vals, y_vals, experiment_params=experiment_params, is_sample=is_sample,
        )
    if experiment_id == "wave_resonance":
        return _fit_wave_resonance(
            x_vals, y_vals, experiment_params=experiment_params,
        )

    return _fit_general(
        experiment_id,
        (x_vals, y_vals),
        (x_key, y_key),
        (units_map.get(x_key, ""), units_map.get(y_key, "")),
        experiment_params,
        is_sample=is_sample,
    )


def _matching_saved_experiment_id(
    experiment_id: str,
    saved: SavedRunData | None,
) -> str:
    if saved is None or saved.pair is None:
        return "generic"
    expected_axes = _PHYSICAL_FIT_AXES.get(experiment_id)
    if expected_axes is None:
        return "generic"
    x_name = saved.pair[0].name.strip().casefold()
    y_name = saved.pair[1].name.strip().casefold()
    exp_x = expected_axes[0].strip().casefold()
    exp_y = expected_axes[1].strip().casefold()
    if (exp_x in x_name and exp_y in y_name) or (x_name == exp_x and y_name == exp_y):
        return experiment_id
    return "generic"


def _with_placeholders(series: DataSeries) -> list[float]:
    return [math.nan if value is None else value for value in series.values]


def _fit_series(
    experiment_id: str, series: dict[str, list[float]], saved: SavedRunData | None,
) -> dict[str, list[float]] | None:
    if saved is not None:
        return {v.name: _with_placeholders(v) for v in saved.pair} if saved.pair else {}
    axes = _PHYSICAL_FIT_AXES.get(experiment_id)
    if axes is None:
        return None
    if not all(axis in series for axis in axes):
        return {}
    return {axis: series[axis] for axis in axes}


def _load_report_data(
    source: str | None,
    *,
    data_series: dict[str, Sequence[float]] | None,
    run_id: str | None,
    axes: tuple[str, str] | None,
) -> tuple[dict[str, list[float]], dict[str, str], SavedRunData | None]:
    path = (
        Path(source) if source and not source.lstrip().startswith("{") else None
    )
    if path is not None and path.suffix.lower() == ".cap":
        if not path.is_file():
            msg = f"Experiment data file does not exist: {path}"
            raise FileNotFoundError(msg)
        if data_series:
            msg = "Choose a saved archive or supply independent data_series."
            raise ValueError(msg)
        saved = read_saved_run_data(path, run_id=run_id, axes=axes)
        values = {k: _with_placeholders(v) for k, v in saved.series.items()}
        return values, saved.channels, saved
    if run_id is not None or axes is not None:
        msg = "run_id and axes require a saved .cap archive."
        raise ValueError(msg)
    parsed, channels = _load_data_from_file_or_string(source)
    for name, values in (data_series or {}).items():
        _require_finite(values)
        parsed[name] = list(values)
    return parsed, channels, None


def generate_report(  # noqa: PLR0913
    file_path_or_run: str | None = None,
    experiment_id: str = "generic",
    *,
    data_series: dict[str, Sequence[float]] | None = None,
    title: str | None = None,
    apparatus: list[str] | None = None,
    run_id: str | None = None,
    axes: tuple[str, str] | None = None,
    experiment_params: dict[str, Any] | None = None,
) -> LabReport:
    """Generate a complete, structured laboratory report with statistics."""
    now_str = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    active_series, parsed_channels, saved = _load_report_data(
        file_path_or_run, data_series=data_series, run_id=run_id, axes=axes,
    )

    (
        cur_title,
        cur_domain,
        cur_equip,
        cur_theory,
        cur_eqs,
        cur_channels,
        cur_questions,
    ) = _get_curriculum_info(experiment_id)

    final_title = title or cur_title
    final_apparatus = apparatus or cur_equip
    final_channels = {**cur_channels, **parsed_channels}

    if not active_series:
        if (
            file_path_or_run == "sample"
            and experiment_id in _CANONICAL_EXPERIMENT_METADATA
        ):
            active_series = _canonical_fallback_series(experiment_id)
            final_title = f"{final_title} [Sample / Demonstration]"
        elif file_path_or_run:
            msg = (
                f"No experimental numeric series could be extracted from "
                f"'{file_path_or_run}'. "
                "Ensure data file exists and contains valid numeric columns."
            )
            raise ValueError(msg)
        else:
            msg = (
                f"No experimental data provided for '{experiment_id}'. "
                "Provide file_path_or_run, data_series, or pass "
                "file_path_or_run='sample' for demonstration."
            )
            raise ValueError(msg)

    units_map = {
        "Frequency": "Hz",
        "Stopping Voltage": "V",
        "Resistor Voltage": "V",
        "Volume": "mL",
        "Pressure": "kPa",
        "Driver Frequency": "Hz",
        "Amplitude": "m",
        "Position": "m",
        "Angle": "deg",
        "Light Intensity": "V",
        "Time": "s",
        "Voltage": "V",
        "Sound Intensity": "",
        "Total Momentum": "kg*m/s",
        "Acceleration": "m/s^2",
        "Force": "N",
        "x": "",
        "y": "",
    }
    raw_units_map = (
        {key: series.units for key, series in saved.series.items()}
        if saved is not None
        else {}
    )
    if saved is not None and saved.pair is not None:
        raw_units_map[saved.pair[0].name] = saved.pair[0].units
        raw_units_map[saved.pair[1].name] = saved.pair[1].units
    if saved is not None:
        units_map = {
            key: f"Capstone unit ID {series.units}" if series.units else ""
            for key, series in saved.series.items()
        }
    data_summaries = [
        compute_data_summary(
            [value for value in vals if math.isfinite(value)],
            name,
            units_map.get(name, ""),
        )
        for name, vals in active_series.items()
    ]

    plotted_data = _fit_series(experiment_id, active_series, saved)
    fit_experiment_id = (
        experiment_id
        if saved is None
        else _matching_saved_experiment_id(experiment_id, saved)
    )
    regression, error_analysis, ascii_plot = _compute_fit(
        fit_experiment_id,
        active_series if plotted_data is None else plotted_data,
        units_map,
        raw_units_map=raw_units_map,
        experiment_params=experiment_params,
        is_sample=(file_path_or_run == "sample"),
    )

    run_name = None if saved is None else saved.run_id
    if (
        file_path_or_run
        and file_path_or_run != "sample"
        and not file_path_or_run.lstrip().startswith("{")
        and not Path(file_path_or_run).is_file()
    ):
        run_name = file_path_or_run

    metadata = ExperimentMetadata(
        experiment_id=experiment_id,
        title=final_title,
        date=now_str,
        apparatus=final_apparatus,
        domain=cur_domain,
        description=cur_theory,
        channels_or_sensors=final_channels,
        run_name=run_name,
    )

    conclusion = f"Experimental data for {final_title} was summarized. "
    if regression:
        conclusion += "The selected axes were analyzed with OLS. "
    if regression and regression.r_squared is not None:
        conclusion += f"The fit achieved R^2 = {regression.r_squared:.4f}. "
    if error_analysis:
        primary = error_analysis[0]
        conclusion += (
            f"Derived {primary.parameter_name}: {primary.experimental_value:.3e} "
            f"(accepted: {primary.accepted_value:.3e} {primary.unit}, "
            f"error: {primary.relative_error_percent:.2f}%)."
        )

    return LabReport(
        metadata=metadata,
        theory_summary=cur_theory,
        governing_equations=cur_eqs,
        data_summaries=data_summaries,
        regression=regression,
        error_analysis=error_analysis,
        ascii_plot=ascii_plot,
        raw_data_points=_report_points(active_series),
        plotted_data_points=(
            None if plotted_data is None else _report_points(plotted_data)
        ),
        discussion_questions=cur_questions,
        conclusion=conclusion,
    )


def _report_points(series: dict[str, list[float]]) -> dict[str, list[float | None]]:
    return {
        k: [v if math.isfinite(v) else None for v in values]
        for k, values in series.items()
    }

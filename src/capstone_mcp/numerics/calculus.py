# Copyright 2026 Capstone MCP contributors.
"""Numerical differentiation, trapezoidal integration, and nonlinear curve models."""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING, Final

from capstone_mcp.numerics.spectral import compute_power_spectrum

if TYPE_CHECKING:
    from collections.abc import Sequence

MIN_CALCULUS_POINTS: Final = 2
MIN_EXPONENTIAL_POINTS: Final = 3
MIN_SINUSOID_POINTS: Final = 4
MIN_PHASE_MATCH_POINTS: Final = 6
MAX_PREVIEW_SAMPLES: Final = 256
SINGULAR_EPSILON: Final = 1e-15
GOLDEN_RATIO_CONJUGATE: Final = (math.sqrt(5.0) - 1.0) / 2.0
GOLDEN_SEARCH_ITERS: Final = 48
FREQUENCY_GRID_STEPS: Final = 64


@dataclass(frozen=True)
class DerivativeResult:
    """First numerical derivative dy/dx over strictly increasing samples."""

    count: int
    derivatives: list[float]
    min_value: float
    max_value: float
    mean_value: float
    peak_abs_value: float
    peak_x: float
    truncated: bool


@dataclass(frozen=True)
class IntegralResult:
    """Trapezoidal definite integral and bounded cumulative curve."""

    count: int
    total_area: float
    abs_area: float
    cumulative: list[float]
    x_start: float
    x_end: float
    truncated: bool


@dataclass(frozen=True)
class ExponentialFitResult:
    """Exponential fit y = offset + amplitude_at_start * exp(rate * (x - x_start))."""

    count: int
    amplitude: float | None
    amplitude_at_start: float
    x_start: float
    rate: float
    offset: float
    tau: float | None
    r_squared: float
    rmse: float
    with_offset: bool


@dataclass(frozen=True)
class SinusoidFitResult:
    """Sinusoidal fit y = offset + amplitude * sin(angular_freq * x + phase_rad)."""

    count: int
    offset: float
    amplitude: float
    frequency_hz: float
    angular_freq_rad_s: float
    period_s: float
    phase_rad: float
    phase_deg: float
    r_squared: float
    rmse: float


@dataclass(frozen=True)
class PhaseDifferenceResult:
    """Relative phase comparison between two waveforms at one angular frequency."""

    count: int
    frequency_hz: float
    angular_freq_rad_s: float
    reference: SinusoidFitResult
    target: SinusoidFitResult
    phase_diff_rad: float
    phase_diff_deg: float
    amplitude_ratio: float


def _validate_monotonic_xy(
    x: Sequence[float],
    y: Sequence[float],
    *,
    min_points: int = MIN_CALCULUS_POINTS,
) -> tuple[list[float], list[float]]:
    if len(x) != len(y):
        msg = f"Mismatched lengths: len(x)={len(x)} vs len(y)={len(y)}"
        raise ValueError(msg)
    if len(x) < min_points:
        msg = f"Need at least {min_points} samples, got {len(x)}."
        raise ValueError(msg)
    xs = [float(v) for v in x]
    ys = [float(v) for v in y]
    if not all(math.isfinite(v) for v in (*xs, *ys)):
        msg = "Samples must contain only finite numbers."
        raise ValueError(msg)
    if any(b <= a for a, b in pairwise(xs)):
        msg = "x values must be strictly increasing for numerical calculus."
        raise ValueError(msg)
    return xs, ys


def _validate_finite_xy(
    x: Sequence[float],
    y: Sequence[float],
    *,
    min_points: int,
) -> tuple[list[float], list[float]]:
    if len(x) != len(y):
        msg = f"Mismatched lengths: len(x)={len(x)} vs len(y)={len(y)}"
        raise ValueError(msg)
    if len(x) < min_points:
        msg = f"Need at least {min_points} samples, got {len(x)}."
        raise ValueError(msg)
    xs = [float(v) for v in x]
    ys = [float(v) for v in y]
    if not all(math.isfinite(v) for v in (*xs, *ys)):
        msg = "Samples must contain only finite numbers."
        raise ValueError(msg)
    if min(xs) == max(xs):
        msg = "Independent variable x has zero variance."
        raise ValueError(msg)
    return xs, ys


def _solve_linear_system(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    """Solve a small dense linear system with scaled partial pivoting."""
    size = len(rhs)
    aug = [[*row, b] for row, b in zip(matrix, rhs, strict=True)]
    for col in range(size):
        pivot = max(range(col, size), key=lambda r: abs(aug[r][col]))
        aug[col], aug[pivot] = aug[pivot], aug[col]
        diag = aug[col][col]
        if abs(diag) <= SINGULAR_EPSILON:
            msg = "Design matrix is singular or ill-conditioned."
            raise ValueError(msg)
        for j in range(col, size + 1):
            aug[col][j] /= diag
        for row in range(size):
            if row == col or aug[row][col] == 0.0:
                continue
            factor = aug[row][col]
            for j in range(col, size + 1):
                aug[row][j] -= factor * aug[col][j]
    return [aug[i][size] for i in range(size)]


def _r_squared_and_rmse(
    observed: list[float],
    predicted: list[float],
) -> tuple[float, float]:
    n = len(observed)
    mean_y = math.fsum(observed) / n
    ss_tot = math.fsum((v - mean_y) ** 2 for v in observed)
    ss_res = math.fsum((o - p) ** 2 for o, p in zip(observed, predicted, strict=True))
    r2 = max(0.0, min(1.0, 1.0 - ss_res / ss_tot)) if ss_tot > 0 else 1.0
    rmse = math.sqrt(ss_res / n)
    return r2, rmse


def compute_derivative(x: Sequence[float], y: Sequence[float]) -> DerivativeResult:
    """Compute first derivative dy/dx using central differences internally."""
    xs, ys = _validate_monotonic_xy(x, y, min_points=MIN_CALCULUS_POINTS)
    n = len(xs)
    derivs: list[float] = []
    for i in range(n):
        if i == 0:
            slope = (ys[1] - ys[0]) / (xs[1] - xs[0])
        elif i == n - 1:
            slope = (ys[-1] - ys[-2]) / (xs[-1] - xs[-2])
        else:
            slope = (ys[i + 1] - ys[i - 1]) / (xs[i + 1] - xs[i - 1])
        if not math.isfinite(slope):
            msg = "Derivative calculation exceeds floating-point precision."
            raise ValueError(msg)
        derivs.append(slope)

    peak_idx = max(range(n), key=lambda idx: abs(derivs[idx]))
    return DerivativeResult(
        count=n,
        derivatives=derivs[:MAX_PREVIEW_SAMPLES],
        min_value=min(derivs),
        max_value=max(derivs),
        mean_value=math.fsum(derivs) / n,
        peak_abs_value=abs(derivs[peak_idx]),
        peak_x=xs[peak_idx],
        truncated=n > MAX_PREVIEW_SAMPLES,
    )


def compute_integral(x: Sequence[float], y: Sequence[float]) -> IntegralResult:
    """Compute signed and absolute trapezoidal integrals over x."""
    xs, ys = _validate_monotonic_xy(x, y, min_points=MIN_CALCULUS_POINTS)
    n = len(xs)
    cumulative: list[float] = [0.0]
    net = 0.0
    abs_total = 0.0
    for (x0, y0), (x1, y1) in pairwise(zip(xs, ys, strict=True)):
        dx = x1 - x0
        segment = 0.5 * (y0 + y1) * dx
        net += segment
        if (y0 >= 0.0 and y1 >= 0.0) or (y0 <= 0.0 and y1 <= 0.0):
            abs_total += abs(segment)
        else:
            # Exact zero-crossing split for trapezoidal |y| integral.
            denom = abs(y0) + abs(y1)
            frac = abs(y0) / denom if denom > 0.0 else 0.5
            dx1 = dx * frac
            dx2 = dx - dx1
            abs_total += 0.5 * abs(y0) * dx1 + 0.5 * abs(y1) * dx2
        if not math.isfinite(net) or not math.isfinite(abs_total):
            msg = "Integral exceeds finite floating-point precision."
            raise ValueError(msg)
        cumulative.append(net)

    return IntegralResult(
        count=n,
        total_area=net,
        abs_area=abs_total,
        cumulative=cumulative[:MAX_PREVIEW_SAMPLES],
        x_start=xs[0],
        x_end=xs[-1],
        truncated=n > MAX_PREVIEW_SAMPLES,
    )


def _solve_2param_exp(
    dx: list[float],
    ys: list[float],
) -> tuple[float, float, float]:
    """Weighted log-linearized fit y = a_start * exp(rate * dx) on positive y."""
    log_y = [math.log(v) for v in ys]
    # Weight by y^2 so residuals approximate nonlinear least squares in y-space.
    weights = [v * v for v in ys]
    w_sum = math.fsum(weights)
    if w_sum <= 0.0:
        msg = "Exponential samples must not all be zero."
        raise ValueError(msg)
    mean_x = math.fsum(w * xi for w, xi in zip(weights, dx, strict=True)) / w_sum
    mean_l = math.fsum(w * li for w, li in zip(weights, log_y, strict=True)) / w_sum
    sxx = math.fsum(w * (xi - mean_x) ** 2 for w, xi in zip(weights, dx, strict=True))
    if sxx <= 0.0:
        msg = "Independent variable has zero variance."
        raise ValueError(msg)
    sxl = math.fsum(
        w * (xi - mean_x) * (li - mean_l)
        for w, xi, li in zip(weights, dx, log_y, strict=True)
    )
    rate = sxl / sxx
    log_a = mean_l - rate * mean_x
    a_shifted = math.exp(log_a)
    preds = [a_shifted * math.exp(rate * xi) for xi in dx]
    ss_res = math.fsum((o - p) ** 2 for o, p in zip(ys, preds, strict=True))
    return a_shifted, rate, ss_res


def _fit_offset_exp_for_rate(
    dx: list[float],
    ys: list[float],
    rate: float,
) -> tuple[float, float, float]:
    """Exact linear least squares for y = offset + a_start * exp(rate * dx)."""
    try:
        basis = [math.exp(rate * xi) for xi in dx]
    except OverflowError:
        return math.inf, 0.0, 0.0
    if not all(math.isfinite(b) for b in basis):
        return math.inf, 0.0, 0.0
    n = len(ys)
    s1 = float(n)
    sb = math.fsum(basis)
    sbb = math.fsum(b * b for b in basis)
    sy = math.fsum(ys)
    sby = math.fsum(b * y for b, y in zip(basis, ys, strict=True))
    try:
        offset, a_shifted = _solve_linear_system([[s1, sb], [sb, sbb]], [sy, sby])
    except ValueError:
        return math.inf, 0.0, 0.0
    preds = [offset + a_shifted * b for b in basis]
    ss_res = math.fsum((y - p) ** 2 for y, p in zip(ys, preds, strict=True))
    if not math.isfinite(a_shifted) or not math.isfinite(ss_res):
        return math.inf, 0.0, 0.0
    return ss_res, offset, a_shifted


def _amplitude_at_origin(a_shifted: float, rate: float, shift_x: float) -> float | None:
    try:
        val = a_shifted * math.exp(-rate * shift_x)
    except OverflowError:
        return None
    return val if math.isfinite(val) else None


def _fit_offset_exponential_branch(
    dx: list[float],
    ys: list[float],
    x_span: float,
) -> tuple[float, float, float]:
    """Profiled golden-section fit for 3-parameter offset + a * exp(rate * dx)."""
    max_rate = 20.0 / x_span
    steps = 80
    candidates = [
        -max_rate + (2.0 * max_rate * idx) / steps for idx in range(steps + 1)
    ]
    best_rate = 0.0
    best_sse = math.inf
    for cand in candidates:
        if abs(cand) < 1e-6 / x_span:
            continue
        sse, _, _ = _fit_offset_exp_for_rate(dx, ys, cand)
        if sse < best_sse:
            best_sse = sse
            best_rate = cand
    if not math.isfinite(best_sse):
        msg = "Unable to fit 3-parameter exponential model to supplied data."
        raise ValueError(msg)

    step = (2.0 * max_rate) / steps
    lo = max(-max_rate, best_rate - step)
    hi = min(max_rate, best_rate + step)
    c1 = hi - GOLDEN_RATIO_CONJUGATE * (hi - lo)
    c2 = lo + GOLDEN_RATIO_CONJUGATE * (hi - lo)
    f1 = _fit_offset_exp_for_rate(dx, ys, c1)[0]
    f2 = _fit_offset_exp_for_rate(dx, ys, c2)[0]
    for _ in range(GOLDEN_SEARCH_ITERS):
        if f1 < f2:
            hi = c2
            c2, f2 = c1, f1
            c1 = hi - GOLDEN_RATIO_CONJUGATE * (hi - lo)
            f1 = _fit_offset_exp_for_rate(dx, ys, c1)[0]
        else:
            lo = c1
            c1, f1 = c2, f2
            c2 = lo + GOLDEN_RATIO_CONJUGATE * (hi - lo)
            f2 = _fit_offset_exp_for_rate(dx, ys, c2)[0]
    rate = 0.5 * (lo + hi)
    sse, offset, a_shifted = _fit_offset_exp_for_rate(dx, ys, rate)
    if not math.isfinite(sse):
        msg = "Exponential fit diverged numerically."
        raise ValueError(msg)
    return rate, offset, a_shifted


def fit_exponential_decay(
    x: Sequence[float],
    y: Sequence[float],
    *,
    with_offset: bool = False,
) -> ExponentialFitResult:
    """Fit exponential y = offset + amplitude_at_start * exp(rate * (x - x_start))."""
    min_pts = MIN_EXPONENTIAL_POINTS + (1 if with_offset else 0)
    xs, ys = _validate_finite_xy(x, y, min_points=min_pts)
    shift_x = min(xs)
    x_span = max(xs) - shift_x
    dx = [v - shift_x for v in xs]

    if not with_offset:
        if any(v <= 0.0 for v in ys):
            msg = (
                "Two-parameter exponential fit requires strictly positive y; "
                "set with_offset=true when an offset asymptote is present."
            )
            raise ValueError(msg)
        a_shifted, rate, _ = _solve_2param_exp(dx, ys)
        offset = 0.0
    else:
        rate, offset, a_shifted = _fit_offset_exponential_branch(dx, ys, x_span)

    preds = [offset + a_shifted * math.exp(rate * dxi) for dxi in dx]
    r2, rmse = _r_squared_and_rmse(ys, preds)
    tau = (-1.0 / rate) if rate < 0.0 else None
    amplitude = _amplitude_at_origin(a_shifted, rate, shift_x)
    return ExponentialFitResult(
        count=len(xs),
        amplitude=amplitude,
        amplitude_at_start=a_shifted,
        x_start=shift_x,
        rate=rate,
        offset=offset,
        tau=tau,
        r_squared=r2,
        rmse=rmse,
        with_offset=with_offset,
    )


def _sinusoid_sse_at_omega(
    xs: list[float],
    ys: list[float],
    omega: float,
) -> tuple[float, float, float, float]:
    """Solve y = c0 + c1*cos(w*x) + c2*sin(w*x) and return (sse, c0, A, phi)."""
    if omega <= 0.0 or not math.isfinite(omega):
        return math.inf, 0.0, 0.0, 0.0
    cos_vals = [math.cos(omega * xi) for xi in xs]
    sin_vals = [math.sin(omega * xi) for xi in xs]
    n = float(len(xs))
    sc = math.fsum(cos_vals)
    ss = math.fsum(sin_vals)
    scc = math.fsum(c * c for c in cos_vals)
    sss = math.fsum(s * s for s in sin_vals)
    scs = math.fsum(c * s for c, s in zip(cos_vals, sin_vals, strict=True))
    sy = math.fsum(ys)
    scy = math.fsum(c * y for c, y in zip(cos_vals, ys, strict=True))
    ssy = math.fsum(s * y for s, y in zip(sin_vals, ys, strict=True))
    try:
        c0, b_cos, b_sin = _solve_linear_system(
            [[n, sc, ss], [sc, scc, scs], [ss, scs, sss]],
            [sy, scy, ssy],
        )
    except ValueError:
        return math.inf, 0.0, 0.0, 0.0

    # c1*cos(wx) + c2*sin(wx) = A * sin(wx + phi), where c1=A*sin(phi), c2=A*cos(phi)
    amplitude = math.hypot(b_cos, b_sin)
    phase_rad = math.atan2(b_cos, b_sin)
    preds = [
        c0 + b_cos * c + b_sin * s
        for c, s in zip(cos_vals, sin_vals, strict=True)
    ]
    sse = math.fsum((y - p) ** 2 for y, p in zip(ys, preds, strict=True))
    return sse, c0, amplitude, phase_rad


def _estimate_initial_omega(xs: list[float], ys: list[float]) -> float:
    x_span = max(xs) - min(xs)
    try:
        spec = compute_power_spectrum(
            xs, ys, window="hann", remove_dc=True, top_peaks=1,
        )
        if spec.peaks and spec.peaks[0].frequency_hz > 0.0:
            return 2.0 * math.pi * spec.peaks[0].frequency_hz
    except ValueError:
        pass

    # Fallback grid scan across 0.5 to N/2 cycles in the sample window.
    f_min = 0.5 / x_span
    f_max = max(f_min * 2.0, (len(xs) / 2.2) / x_span)
    best_omega = 2.0 * math.pi * f_min
    best_sse = math.inf
    for idx in range(FREQUENCY_GRID_STEPS + 1):
        freq = f_min + ((f_max - f_min) * idx) / FREQUENCY_GRID_STEPS
        omega = 2.0 * math.pi * freq
        sse, _, _, _ = _sinusoid_sse_at_omega(xs, ys, omega)
        if sse < best_sse:
            best_sse = sse
            best_omega = omega
    return best_omega


def fit_sinusoid_series(
    x: Sequence[float],
    y: Sequence[float],
    *,
    frequency_hz: float | None = None,
) -> SinusoidFitResult:
    """Fit y = offset + amplitude * sin(2*pi*frequency*x + phase_rad)."""
    xs, ys = _validate_finite_xy(x, y, min_points=MIN_SINUSOID_POINTS)
    shift_x = min(xs)
    dx = [xi - shift_x for xi in xs]
    if frequency_hz is not None:
        if not math.isfinite(frequency_hz) or frequency_hz <= 0.0:
            msg = "frequency_hz must be finite and strictly positive."
            raise ValueError(msg)
        omega = 2.0 * math.pi * frequency_hz
    else:
        omega_est = _estimate_initial_omega(dx, ys)
        x_span = max(dx)
        half_width = max(0.25 * omega_est, (2.0 * math.pi) / x_span)
        lo = max(1e-6, omega_est - half_width)
        hi = omega_est + half_width
        c1 = hi - GOLDEN_RATIO_CONJUGATE * (hi - lo)
        c2 = lo + GOLDEN_RATIO_CONJUGATE * (hi - lo)
        f1 = _sinusoid_sse_at_omega(dx, ys, c1)[0]
        f2 = _sinusoid_sse_at_omega(dx, ys, c2)[0]
        for _ in range(GOLDEN_SEARCH_ITERS):
            if f1 < f2:
                hi = c2
                c2, f2 = c1, f1
                c1 = hi - GOLDEN_RATIO_CONJUGATE * (hi - lo)
                f1 = _sinusoid_sse_at_omega(dx, ys, c1)[0]
            else:
                lo = c1
                c1, f1 = c2, f2
                c2 = lo + GOLDEN_RATIO_CONJUGATE * (hi - lo)
                f2 = _sinusoid_sse_at_omega(dx, ys, c2)[0]
        omega = 0.5 * (lo + hi)

    sse, offset, amplitude, phase_shifted = _sinusoid_sse_at_omega(dx, ys, omega)
    if not math.isfinite(sse):
        msg = "Sinusoid fit could not resolve a unique harmonic model."
        raise ValueError(msg)

    preds = [
        offset + amplitude * math.sin(omega * dxi + phase_shifted)
        for dxi in dx
    ]
    r2, rmse = _r_squared_and_rmse(ys, preds)
    phase_rad = _wrap_pi(phase_shifted - omega * shift_x)
    freq_hz = omega / (2.0 * math.pi)
    return SinusoidFitResult(
        count=len(xs),
        offset=offset,
        amplitude=amplitude,
        frequency_hz=freq_hz,
        angular_freq_rad_s=omega,
        period_s=1.0 / freq_hz,
        phase_rad=phase_rad,
        phase_deg=math.degrees(phase_rad),
        r_squared=r2,
        rmse=rmse,
    )


def _wrap_pi(rad: float) -> float:
    return math.atan2(math.sin(rad), math.cos(rad))


def compare_sinusoid_phase(
    x: Sequence[float],
    reference_y: Sequence[float],
    target_y: Sequence[float],
    *,
    frequency_hz: float | None = None,
) -> PhaseDifferenceResult:
    """Measure relative phase lead/lag (target minus reference) at shared frequency."""
    if len(x) != len(reference_y) or len(x) != len(target_y):
        msg = "x, reference_y, and target_y must have identical lengths."
        raise ValueError(msg)
    if len(x) < MIN_PHASE_MATCH_POINTS:
        msg = f"Need at least {MIN_PHASE_MATCH_POINTS} samples for phase comparison."
        raise ValueError(msg)
    ref_fit = fit_sinusoid_series(x, reference_y, frequency_hz=frequency_hz)
    tgt_fit = fit_sinusoid_series(
        x,
        target_y,
        frequency_hz=ref_fit.frequency_hz,
    )
    diff_rad = _wrap_pi(tgt_fit.phase_rad - ref_fit.phase_rad)
    ratio = (
        tgt_fit.amplitude / ref_fit.amplitude
        if ref_fit.amplitude > SINGULAR_EPSILON
        else math.inf
    )
    return PhaseDifferenceResult(
        count=ref_fit.count,
        frequency_hz=ref_fit.frequency_hz,
        angular_freq_rad_s=ref_fit.angular_freq_rad_s,
        reference=ref_fit,
        target=tgt_fit,
        phase_diff_rad=diff_rad,
        phase_diff_deg=math.degrees(diff_rad),
        amplitude_ratio=ratio,
    )

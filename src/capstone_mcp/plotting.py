# Copyright 2026 Capstone MCP contributors.
"""Render measurement scatter plots without altering the Capstone workbook."""

from __future__ import annotations

import math
from functools import cache
from io import BytesIO
from itertools import pairwise
from pathlib import Path
from typing import Annotated, Final, Literal, Self

from PIL import Image, ImageDraw, ImageFont
from pydantic import Field, FiniteFloat, model_validator

from capstone_mcp.analysis import AnalysisError, FitInput, LinearFit, linear_fit
from capstone_mcp.models import Model
from capstone_mcp.numerics import (
    fit_exponential_decay,
    fit_polynomial_series,
    fit_sinusoid_series,
)

SIZE: Final = (1000, 640)
PLOT_BOX: Final = (110, 100, 940, 510)
FONT_PATH: Final = "C:/Windows/Fonts/malgun.ttf"
_FONT_CANDIDATES: Final[tuple[str, ...]] = (
    FONT_PATH,
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
)
TICK_COUNT: Final = 5
DOT_RADIUS: Final = 3
MIN_FONT_SIZE: Final = 8
LINE_ENDPOINTS: Final = 2
CURVE_SAMPLES: Final = 200


class PlotInput(Model):
    """Paired coordinates with explicit bounds, dimensions, and optional fits."""

    x: Annotated[list[FiniteFloat], Field(min_length=1, max_length=100_000)]
    y: Annotated[list[FiniteFloat], Field(min_length=1, max_length=100_000)]
    title: Annotated[str, Field(max_length=80)] = "Measurement data"
    x_label: Annotated[str, Field(max_length=60)] = "x"
    y_label: Annotated[str, Field(max_length=60)] = "y"
    x_range: tuple[FiniteFloat, FiniteFloat] | None = None
    y_range: tuple[FiniteFloat, FiniteFloat] | None = None
    width: Annotated[int, Field(ge=400, le=3200)] = SIZE[0]
    height: Annotated[int, Field(ge=300, le=2400)] = SIZE[1]
    show_grid: bool = True
    connect_points: bool = False
    show_fit: bool = False
    fit_model: Literal[
        "none", "linear", "polynomial", "exponential", "sinusoid",
    ] | None = None
    fit_degree: Annotated[int, Field(ge=1, le=6)] = 2

    @model_validator(mode="after")
    def _validate_ranges(self) -> Self:
        if self.x_range is not None and self.x_range[0] >= self.x_range[1]:
            msg = "x_range minimum must be strictly less than maximum."
            raise ValueError(msg)
        if self.y_range is not None and self.y_range[0] >= self.y_range[1]:
            msg = "y_range minimum must be strictly less than maximum."
            raise ValueError(msg)
        return self


@cache
def _resolve_font_path() -> str | None:
    for candidate in _FONT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    return None


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_path = _resolve_font_path()
    if font_path is not None:
        return ImageFont.truetype(font_path, size)
    return ImageFont.load_default(size=size)


def _extent(values: list[float]) -> tuple[float, float]:
    low, high = min(values), max(values)
    span = high - low
    if not math.isfinite(span):
        msg = "Plot range exceeds finite floating-point precision."
        raise AnalysisError(msg)
    padding = span * 0.05 if span else max(abs(low) * 0.05, 1)
    low, high = low - padding, high + padding
    if not math.isfinite(low) or not math.isfinite(high):
        msg = "Padded plot range exceeds finite floating-point precision."
        raise AnalysisError(msg)
    return low, high


def _resolved_axis_range(
    values: list[float],
    explicit: tuple[float, float] | None,
) -> tuple[float, float]:
    if explicit is None:
        return _extent(values)
    low, high = float(explicit[0]), float(explicit[1])
    if not (math.isfinite(low) and math.isfinite(high)) or low >= high:
        msg = "Plot axis range must specify finite strictly increasing bounds."
        raise AnalysisError(msg)
    if not math.isfinite(high - low):
        msg = "Plot axis span exceeds finite floating-point precision."
        raise AnalysisError(msg)
    return low, high


def _font(
    text: str,
    width: float,
    preferred_size: int,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for size in range(preferred_size, MIN_FONT_SIZE - 1, -1):
        font = _load_font(size)
        if font.getlength(text) <= width:
            return font
    msg = "Plot label cannot fit at a readable size."
    raise AnalysisError(msg)


def _plot_box(width: int, height: int) -> tuple[int, int, int, int]:
    if (width, height) == SIZE:
        return PLOT_BOX
    left = max(95, round(width * 0.11))
    top = max(88, round(height * 0.155))
    right = width - max(45, round(width * 0.06))
    bottom = height - max(115, round(height * 0.203))
    return (left, top, right, bottom)


def clip_segment(
    start: tuple[float, float],
    end: tuple[float, float],
    x_range: tuple[float, float],
    y_range: tuple[float, float],
) -> list[tuple[float, float]]:
    """Clip a line segment to the plot rectangle using Liang-Barsky."""
    x0, y0 = start
    x1, y1 = end
    if not (
        math.isfinite(x0)
        and math.isfinite(y0)
        and math.isfinite(x1)
        and math.isfinite(y1)
    ):
        return []
    dx = x1 - x0
    dy = y1 - y0
    x_min, x_max = x_range
    y_min, y_max = y_range
    t0, t1 = 0.0, 1.0
    for p, q in (
        (-dx, x0 - x_min),
        (dx, x_max - x0),
        (-dy, y0 - y_min),
        (dy, y_max - y0),
    ):
        if p == 0:
            if q < 0:
                return []
            continue
        r = q / p
        if p < 0:
            if r > t1:
                return []
            t0 = max(t0, r)
        else:
            if r < t0:
                return []
            t1 = min(t1, r)
    clipped_start = (x0 + t0 * dx, y0 + t0 * dy)
    clipped_end = (x0 + t1 * dx, y0 + t1 * dy)
    return (
        [clipped_start]
        if clipped_start == clipped_end
        else [clipped_start, clipped_end]
    )


def clip_fit_line(
    fit: LinearFit, x_range: tuple[float, float], y_range: tuple[float, float],
) -> list[tuple[float, float]]:
    """Clip a fitted line to the plot rectangle without duplicate corner points."""
    x_min, x_max = x_range
    y_min, y_max = y_range
    endpoints: set[tuple[float, float]] = set()
    for x in x_range:
        y = fit.slope * x + fit.intercept
        if y_min <= y <= y_max:
            endpoints.add((x, y))
    if fit.slope:
        for y in y_range:
            x = (y - fit.intercept) / fit.slope
            if x_min <= x <= x_max:
                endpoints.add((x, y))
    ordered = sorted(endpoints)
    return [ordered[0], ordered[-1]] if len(ordered) >= LINE_ENDPOINTS else []


def _sample_x_grid(
    x_range: tuple[float, float],
    count: int = CURVE_SAMPLES,
) -> list[float]:
    x_min, x_max = x_range
    step = (x_max - x_min) / count
    return [x_min + i * step for i in range(count + 1)]


def _compute_fit_overlay(
    samples: PlotInput,
    x_range: tuple[float, float],
) -> tuple[list[tuple[float, float]], str]:
    model = samples.fit_model
    if model is None:
        model = "linear" if samples.show_fit else "none"
    if model == "none":
        return [], ""

    if model == "linear":
        fit = linear_fit(FitInput(x=samples.x, y=samples.y))
        r_squared = "undefined" if fit.r_squared is None else f"{fit.r_squared:.5g}"
        label = (
            f"OLS: y = {fit.slope:.5g} x + {fit.intercept:.5g}"
            f"   R^2 = {r_squared}"
        )
        pts = [(x, fit.slope * x + fit.intercept) for x in x_range]
        return pts, label

    xs = _sample_x_grid(x_range)
    try:
        if model == "polynomial":
            poly = fit_polynomial_series(
                samples.x, samples.y, degree=samples.fit_degree,
            )
            pts = [
                (x, math.fsum(c * (x**p) for p, c in enumerate(poly.coefficients)))
                for x in xs
            ]
            return pts, f"Poly(deg={poly.degree}): R^2 = {poly.r_squared:.5g}"
        if model == "exponential":
            with_offset = min(samples.y) <= 0.0 or samples.y[-1] > samples.y[0]
            exp_res = fit_exponential_decay(
                samples.x, samples.y, with_offset=with_offset,
            )
            pts = []
            for x in xs:
                arg = exp_res.rate * (x - exp_res.x_start)
                y_val = exp_res.offset + exp_res.amplitude_at_start * math.exp(
                    max(-700.0, min(700.0, arg)),
                )
                pts.append((x, y_val))
            tau_part = (
                f"tau = {exp_res.tau:.4g}   " if exp_res.tau is not None else ""
            )
            label = (
                f"Exp: {tau_part}rate = {exp_res.rate:.4g}"
                f"   R^2 = {exp_res.r_squared:.5g}"
            )
            return pts, label
        sin_res = fit_sinusoid_series(samples.x, samples.y)
    except ValueError as exc:
        raise AnalysisError(str(exc)) from exc
    pts = [
        (
            x,
            sin_res.offset
            + sin_res.amplitude
            * math.sin(sin_res.angular_freq_rad_s * x + sin_res.phase_rad),
        )
        for x in xs
    ]
    label = (
        f"Sin: A = {sin_res.amplitude:.4g}"
        f"   f = {sin_res.frequency_hz:.4g} Hz"
        f"   R^2 = {sin_res.r_squared:.5g}"
    )
    return pts, label


def _draw_clipped_polyline(
    draw: ImageDraw.ImageDraw,
    points: list[tuple[float, float]],
    bounds: tuple[tuple[float, float], tuple[float, float]],
    position: object,
    style: tuple[str, int],
) -> None:
    if not points or not callable(position):
        return
    x_range, y_range = bounds
    fill, width = style
    for p0, p1 in pairwise(points):
        seg = clip_segment(p0, p1, x_range, y_range)
        if len(seg) == LINE_ENDPOINTS:
            coords = [position(x, y) for x, y in seg]
            draw.line(coords, fill=fill, width=width)  # type: ignore[arg-type]


def _draw_axes_grid(
    draw: ImageDraw.ImageDraw,
    samples: PlotInput,
    box: tuple[int, int, int, int],
    x_range: tuple[float, float],
    y_range: tuple[float, float],
) -> None:
    left, top, right, bottom = box
    x_min, x_max = x_range
    y_min, y_max = y_range
    normal = _load_font(18)
    for tick in range(TICK_COUNT + 1):
        fraction = tick / TICK_COUNT
        x_value = x_min + fraction * (x_max - x_min)
        y_value = y_min + fraction * (y_max - y_min)
        x_pixel = left + (x_value - x_min) / (x_max - x_min) * (right - left)
        y_pixel = bottom - (y_value - y_min) / (y_max - y_min) * (bottom - top)
        if samples.show_grid:
            draw.line((x_pixel, top, x_pixel, bottom), fill="#e2e8f0")
            draw.line((left, y_pixel, right, y_pixel), fill="#e2e8f0")
        draw.text(
            (x_pixel, bottom + 12), f"{x_value:.4g}",
            anchor="mt", fill="#334155", font=normal,
        )
        draw.text(
            (left - 12, y_pixel), f"{y_value:.4g}",
            anchor="rm", fill="#334155",
            font=_font(f"{y_value:.4g}", left - 20, 18),
        )
    draw.rectangle(box, outline="#64748b", width=1)


def render_plot(samples: PlotInput) -> bytes:
    """Draw axes, samples and an optional regression curve as a standalone PNG."""
    if len(samples.x) != len(samples.y):
        msg = "Plot x and y must contain the same number of samples."
        raise AnalysisError(msg)
    x_min, x_max = _resolved_axis_range(samples.x, samples.x_range)
    y_min, y_max = _resolved_axis_range(samples.y, samples.y_range)
    curve_pts, fit_summary = _compute_fit_overlay(samples, (x_min, x_max))

    size = (samples.width, samples.height)
    box = _plot_box(samples.width, samples.height)
    left, _, right, bottom = box

    def position(x: float, y: float) -> tuple[float, float]:
        return (
            left + (x - x_min) / (x_max - x_min) * (right - left),
            bottom - (y - y_min) / (y_max - y_min) * (bottom - box[1]),
        )

    with Image.new("RGB", size, "white") as image, BytesIO() as output:
        draw = ImageDraw.Draw(image)
        draw.text(
            (left, 24), samples.title, fill="#16202a",
            font=_font(samples.title, right - left, 28),
        )
        draw.text(
            (left, 65), samples.y_label, fill="#334155",
            font=_font(samples.y_label, right - left, 22),
        )
        _draw_axes_grid(draw, samples, box, (x_min, x_max), (y_min, y_max))

        if samples.connect_points:
            _draw_clipped_polyline(
                draw,
                list(zip(samples.x, samples.y, strict=True)),
                ((x_min, x_max), (y_min, y_max)),
                position,
                ("#94a3b8", 1),
            )
        _draw_clipped_polyline(
            draw,
            curve_pts,
            ((x_min, x_max), (y_min, y_max)),
            position,
            ("#d14b28", 2),
        )

        for x, y in zip(samples.x, samples.y, strict=True):
            if not (x_min <= x <= x_max and y_min <= y <= y_max):
                continue
            px, py = position(x, y)
            draw.ellipse(
                (px - DOT_RADIUS, py - DOT_RADIUS,
                 px + DOT_RADIUS, py + DOT_RADIUS),
                fill="#1769aa",
            )
        draw.text(
            ((left + right) / 2, bottom + 50), samples.x_label,
            anchor="mt", fill="#334155",
            font=_font(samples.x_label, right - left, 22),
        )
        footer = f"n = {len(samples.x)}"
        if fit_summary:
            footer += f"   {fit_summary}"
        footer_y = min(samples.height - 33, bottom + 97)
        draw.text(
            (left, footer_y), footer, fill="#334155",
            font=_font(footer, right - left, 18),
        )
        image.save(output, format="PNG")
        return output.getvalue()

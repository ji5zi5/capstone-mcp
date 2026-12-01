# Copyright 2026 Capstone MCP contributors.
"""Geometry and real-image verification for numeric plotting."""

from io import BytesIO

import pytest
from PIL import Image

from capstone_mcp import plotting
from capstone_mcp.analysis import AnalysisError, FitInput, linear_fit
from capstone_mcp.plotting import PlotInput, clip_fit_line, clip_segment, render_plot


def test_negative_fit_keeps_both_rectangle_corners() -> None:
    # Given
    fit = linear_fit(FitInput(x=[0, 0.5, 1], y=[1, 0.5, 0]))
    # When
    endpoints = clip_fit_line(fit, (0, 1), (0, 1))
    # Then
    assert endpoints == [(0, 1), (1, 0)]


def test_plot_returns_decodable_nonblank_image() -> None:
    # Given
    samples = PlotInput(x=[0, 1, 2], y=[3, 2, 1], show_fit=True)
    # When
    png = render_plot(samples)
    # Then
    with Image.open(BytesIO(png)) as image:
        assert image.size == (1000, 640)
        assert image.getextrema() != ((255, 255), (255, 255), (255, 255))


def test_plot_supports_custom_size_ranges_and_nonlinear_fits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(plotting, "_resolve_font_path", lambda: None)
    xs = [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
    ys = [1.0 + 0.5 * x * x for x in xs]
    samples = PlotInput(
        x=xs,
        y=ys,
        title="Custom plot",
        x_range=(0.2, 2.8),
        y_range=(0.0, 6.0),
        width=1280,
        height=720,
        connect_points=True,
        fit_model="polynomial",
        fit_degree=2,
    )
    png = render_plot(samples)
    with Image.open(BytesIO(png)) as image:
        assert image.size == (1280, 720)
        assert image.getextrema() != ((255, 255), (255, 255), (255, 255))


def test_plot_exponential_and_sinusoid_and_clip_segment() -> None:
    clipped = clip_segment((-1.0, -1.0), (3.0, 3.0), (0.0, 2.0), (0.0, 1.5))
    assert clipped == [(0.0, 0.0), (1.5, 1.5)]

    exp_png = render_plot(
        PlotInput(
            x=[0.0, 0.5, 1.0, 1.5, 2.0],
            y=[5.0, 3.03, 1.84, 1.12, 0.68],
            fit_model="exponential",
        ),
    )
    with Image.open(BytesIO(exp_png)) as img:
        assert img.size == (1000, 640)

    sin_png = render_plot(
        PlotInput(
            x=[0.0, 0.2, 0.4, 0.6, 0.8, 1.0, 1.2],
            y=[0.0, 0.95, 0.59, -0.59, -0.95, 0.0, 0.95],
            fit_model="sinusoid",
        ),
    )
    with Image.open(BytesIO(sin_png)) as img:
        assert img.size == (1000, 640)


def test_plot_rejects_invalid_axis_range() -> None:
    with pytest.raises(ValueError, match="strictly less than"):
        _ = PlotInput(x=[0.0, 1.0], y=[0.0, 1.0], x_range=(5.0, 5.0))
    with pytest.raises(AnalysisError):
        _ = render_plot(PlotInput(x=[0.0, 1.0], y=[0.0]))

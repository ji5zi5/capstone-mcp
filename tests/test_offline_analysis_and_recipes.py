# Copyright 2026 Capstone MCP contributors.
"""Tests for capstone_analyze_data, numerics calculus, new recipes, and .cap report fixes."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from capstone_mcp.data_sources.adapters.capfile import read_saved_run_data
from capstone_mcp.numerics import (
    compare_sinusoid_phase,
    compute_derivative,
    compute_integral,
    fit_exponential_decay,
    fit_sinusoid_series,
)
from capstone_mcp.offline_analysis import AnalysisAction, AnalyzeDataRequest
from capstone_mcp.recipes import (
    MomentumConservationRecipe,
    NewtonSecondLawRecipe,
    RCCircuitRecipe,
    WaveResonanceRecipe,
    run_experiment_macro,
)
from capstone_mcp.reports import generate_report
from capstone_mcp.server import capstone_analyze_data
from tests.test_experiment_analysis import _DatasetSpec, _write_cap

_REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. Deep Numerics Calculus, Exponential, Sinusoid, & Phase Diff
# ---------------------------------------------------------------------------


def test_derivative_and_integral_on_quadratic_and_impulse() -> None:
    xs = [0.0, 0.5, 1.0, 1.5, 2.0]
    ys = [x * x for x in xs]  # dy/dx = 2x
    deriv = compute_derivative(xs, ys)
    assert deriv.count == 5
    assert deriv.derivatives[1] == pytest.approx(1.0)
    assert deriv.derivatives[2] == pytest.approx(2.0)
    assert deriv.derivatives[3] == pytest.approx(3.0)
    assert deriv.peak_x == pytest.approx(2.0)

    # Triangle impulse from x=0 to 2, peak=4 -> net area = 4.0
    tri_x = [0.0, 1.0, 2.0]
    tri_y = [0.0, 4.0, 0.0]
    integ = compute_integral(tri_x, tri_y)
    assert integ.total_area == pytest.approx(4.0)
    assert integ.abs_area == pytest.approx(4.0)

    # Bipolar triangle -> net area = 0.0, abs_area = 2.0
    bi_x = [0.0, 1.0, 2.0]
    bi_y = [2.0, 0.0, -2.0]
    bi_int = compute_integral(bi_x, bi_y)
    assert bi_int.total_area == pytest.approx(0.0, abs=1e-9)
    assert bi_int.abs_area == pytest.approx(2.0)


def test_exponential_decay_and_shifted_offset_charging() -> None:
    # 2-param decay shifted to start at t=1000.0 (verifies shift_x overflow guard)
    times = [1000.0 + 0.1 * i for i in range(12)]
    tau = 0.5
    ys = [5.0 * math.exp(-(t - 1000.0) / tau) for t in times]
    decay = fit_exponential_decay(times, ys, with_offset=False)
    assert decay.tau == pytest.approx(0.5, rel=1e-4)
    assert decay.amplitude_at_start == pytest.approx(5.0, rel=1e-4)
    assert decay.r_squared == pytest.approx(1.0, rel=1e-5)

    # 3-param charging curve: V(t) = 10 * (1 - exp(-t / 0.4))
    ch_t = [0.0 + 0.1 * i for i in range(15)]
    ch_v = [10.0 * (1.0 - math.exp(-t / 0.4)) for t in ch_t]
    charging = fit_exponential_decay(ch_t, ch_v, with_offset=True)
    assert charging.tau == pytest.approx(0.4, rel=1e-2)
    assert charging.offset == pytest.approx(10.0, rel=1e-2)
    assert charging.r_squared > 0.999


def test_sinusoid_fit_and_phase_difference() -> None:
    times = [50.0 + 0.01 * i for i in range(64)]  # 50s offset tests phase stability
    freq = 2.5
    omega = 2.0 * math.pi * freq
    ref = [3.0 * math.sin(omega * t + 0.2) + 1.0 for t in times]
    tgt = [1.5 * math.sin(omega * t + 0.2 + math.pi / 3.0) - 0.5 for t in times]

    sin_fit = fit_sinusoid_series(times, ref)
    assert sin_fit.frequency_hz == pytest.approx(2.5, rel=1e-2)
    assert sin_fit.amplitude == pytest.approx(3.0, rel=1e-2)
    assert sin_fit.offset == pytest.approx(1.0, abs=1e-2)
    assert sin_fit.r_squared > 0.999

    phase = compare_sinusoid_phase(times, ref, tgt, frequency_hz=2.5)
    assert phase.phase_diff_deg == pytest.approx(60.0, abs=1e-2)
    assert phase.amplitude_ratio == pytest.approx(0.5, rel=1e-3)


# ---------------------------------------------------------------------------
# 2. capstone_analyze_data Inline, File (.cap/.csv), and Failure Contracts
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_capstone_analyze_data_inline_actions() -> None:
    xs = [0.0, 1.0, 2.0, 3.0, 4.0]
    quad_y = [1.0 + 2.0 * x + 3.0 * x * x for x in xs]

    summary_res = await capstone_analyze_data(
        AnalyzeDataRequest(action=AnalysisAction.SUMMARY, y=quad_y),
    )
    assert summary_res.sample_count == 5
    assert summary_res.details["y_summary"]["max"] == pytest.approx(57.0)

    poly_res = await capstone_analyze_data(
        AnalyzeDataRequest(
            action=AnalysisAction.POLYNOMIAL,
            x=xs,
            y=quad_y,
            degree=2,
        ),
    )
    assert poly_res.details["coefficients"] == pytest.approx([1.0, 2.0, 3.0])
    assert poly_res.details["r_squared"] == pytest.approx(1.0)

    w_res = await capstone_analyze_data(
        AnalyzeDataRequest(
            action=AnalysisAction.WEIGHTED_LINEAR,
            x=[1.0, 2.0, 3.0, 4.0],
            y=[2.0, 4.0, 6.0, 100.0],
            weights=[100.0, 100.0, 100.0, 1e-6],
        ),
    )
    assert w_res.details["slope"] == pytest.approx(2.0, rel=1e-3)

    t_fft = [0.01 * i for i in range(128)]
    y_fft = [2.5 * math.sin(2.0 * math.pi * 10.0 * t) for t in t_fft]
    fft_res = await capstone_analyze_data(
        AnalyzeDataRequest(action=AnalysisAction.FFT, x=t_fft, y=y_fft),
    )
    assert fft_res.details["peaks"][0]["frequency_hz"] == pytest.approx(10.0, abs=0.5)

    deriv_res = await capstone_analyze_data(
        AnalyzeDataRequest(action=AnalysisAction.DERIVATIVE, x=xs, y=quad_y),
    )
    assert deriv_res.details["derivatives"][1] == pytest.approx(8.0)

    integ_res = await capstone_analyze_data(
        AnalyzeDataRequest(
            action=AnalysisAction.INTEGRAL,
            x=[0.0, 1.0, 2.0],
            y=[0.0, 2.0, 4.0],
        ),
    )
    assert integ_res.details["total_area"] == pytest.approx(4.0)


@pytest.mark.anyio
async def test_capstone_analyze_data_cap_and_csv_sources(tmp_path: Path) -> None:
    cap_path = tmp_path / "wave.cap"
    times = [0.02 * i for i in range(64)]
    freq = 5.0
    sig1 = [2.0 * math.sin(2.0 * math.pi * freq * t) for t in times]
    sig2 = [1.0 * math.sin(2.0 * math.pi * freq * t + math.pi / 2.0) for t in times]
    _write_cap(
        cap_path,
        [
            _DatasetSpec(
                dataset_id="{r1}",
                source_euid="{s1}",
                source_name="Voltage A",
                values=sig1,
                unit_id=1024,
                numeric_cache=True,
                independent_kind="interval",
                interval_start=0.0,
                interval_step=0.02,
            ),
            _DatasetSpec(
                dataset_id="{r1}",
                source_euid="{s2}",
                source_name="Voltage B",
                values=sig2,
                unit_id=1024,
                numeric_cache=True,
                independent_kind="interval",
                interval_start=0.0,
                interval_step=0.02,
            ),
        ],
        runs={"{r1}": 1},
    )

    fft_cap = await capstone_analyze_data(
        AnalyzeDataRequest(
            action=AnalysisAction.FFT,
            source_path=str(cap_path),
            x_dataset="@independent",
            y_dataset="Voltage A",
            run_id="Run #1",
        ),
    )
    assert fft_cap.provenance is not None
    assert fft_cap.provenance.source_format == "cap"
    assert fft_cap.details["peaks"][0]["frequency_hz"] == pytest.approx(5.0, abs=0.5)

    phase_cap = await capstone_analyze_data(
        AnalyzeDataRequest(
            action=AnalysisAction.PHASE_DIFF,
            source_path=str(cap_path),
            x_dataset="@independent",
            y_dataset=0,
            y2_dataset=1,
            frequency_hz=5.0,
        ),
    )
    assert phase_cap.details["phase_diff_deg"] == pytest.approx(90.0, abs=1e-2)

    comp_cap = await capstone_analyze_data(
        AnalyzeDataRequest(
            action=AnalysisAction.COMPARE_DATASETS,
            source_path=str(cap_path),
            datasets=[0, 1],
        ),
    )
    assert comp_cap.cap_comparison is not None
    assert len(comp_cap.run_comparison or []) == 2

    csv_path = tmp_path / "rc.csv"
    csv_path.write_text(
        "t,v\n0.0,5.0\n0.5,1.8394\n1.0,0.6767\n1.5,0.2489\n",
        encoding="utf-8",
    )
    exp_csv = await capstone_analyze_data(
        AnalyzeDataRequest(
            action=AnalysisAction.EXPONENTIAL,
            source_path=str(csv_path),
            x_dataset="t",
            y_dataset="v",
        ),
    )
    assert exp_csv.provenance is not None
    assert exp_csv.provenance.source_format == "csv"
    assert exp_csv.details["tau"] == pytest.approx(0.5, rel=1e-2)


# ---------------------------------------------------------------------------
# 3. Four New Physics Experiment Recipes
# ---------------------------------------------------------------------------


def test_new_physics_recipes_analyze_and_fail_closed() -> None:
    # 1. RC Circuit
    rc_t = [0.1 * i for i in range(10)]
    rc_v = [5.0 * math.exp(-t / 0.25) for t in rc_t]
    rc_res = run_experiment_macro(
        "rc_circuit",
        action="analyze",
        parameters={
            "times_s": rc_t,
            "voltages_v": rc_v,
            "resistance_ohm": 1000.0,
            "capacitance_f": 0.00025,
        },
    )
    assert rc_res.success is True
    assert rc_res.data["time_constant_tau_s"] == pytest.approx(0.25, rel=1e-3)
    assert rc_res.data["relative_error_percent"] < 0.5

    # 2. Wave Resonance (FFT)
    wt = [0.0005 * i for i in range(256)]
    wy = [
        math.sin(2.0 * math.pi * 250.0 * t) + 0.3 * math.sin(2.0 * math.pi * 750.0 * t)
        for t in wt
    ]
    wave_res = run_experiment_macro(
        "wave_resonance",
        action="analyze",
        parameters={
            "times_s": wt,
            "values": wy,
            "tube_type": "closed_one_end",
            "tube_length_m": 0.34,
            "temperature_c": 20.0,
        },
    )
    assert wave_res.success is True
    assert wave_res.data["fundamental_frequency_hz"] == pytest.approx(250.0, abs=10.0)
    assert wave_res.data["speed_of_sound_exp_mps"] == pytest.approx(340.0, abs=15.0)

    # 3. Momentum Conservation
    mom_res = run_experiment_macro(
        "momentum_conservation",
        action="analyze",
        parameters={
            "mass1_kg": 0.5,
            "mass2_kg": 0.5,
            "v1_initial_mps": 1.0,
            "v2_initial_mps": 0.0,
            "v1_final_mps": 0.5,
            "v2_final_mps": 0.5,
        },
    )
    assert mom_res.success is True
    assert mom_res.data["collision_type"] == "perfectly_inelastic"
    assert mom_res.data["momentum_error_percent"] == pytest.approx(0.0)
    assert mom_res.data["ke_loss_percent"] == pytest.approx(50.0)

    # 4. Newton's 2nd Law (both F-a and x-t quadratic)
    nt = [0.1 * i for i in range(10)]
    nx = [0.2 + 0.5 * t + 0.5 * 3.0 * t * t for t in nt]
    newton_kin = NewtonSecondLawRecipe().analyze(
        {"times_s": nt, "positions_m": nx, "theoretical_acceleration_mps2": 3.0},
    )
    assert newton_kin.status == "completed"
    assert newton_kin.details["acceleration_mps2"] == pytest.approx(3.0, rel=1e-4)

    newton_fa = NewtonSecondLawRecipe().analyze(
        {
            "forces_n": [0.52, 1.02, 1.52, 2.02],
            "accelerations_mps2": [1.0, 2.0, 3.0, 4.0],
            "total_mass_kg": 0.5,
        },
    )
    assert newton_fa.status == "completed"
    assert newton_fa.details["effective_mass_kg"] == pytest.approx(0.5, rel=1e-4)

    # Direct fail-closed sanity checks
    assert RCCircuitRecipe().analyze({"times_s": [0, 1], "voltages_v": [1, 2]}).status == "failed"
    assert WaveResonanceRecipe().analyze({"frequencies_hz": [-5.0]}).status == "failed"
    assert MomentumConservationRecipe().analyze({"mass1_kg": -1.0}).status == "failed"


# ---------------------------------------------------------------------------
# 4. .cap Report Fixes & Multi-sensor Disambiguation
# ---------------------------------------------------------------------------


def test_cap_polarization_radian_report_and_duplicate_channel_disambiguation(
    tmp_path: Path,
) -> None:
    pol_cap = tmp_path / "pol.cap"
    angles_rad = [math.radians(a) for a in (0, 15, 30, 45, 60, 75, 90, 120, 150, 180)]
    intensities = [50.0 * math.cos(a - math.radians(20.0)) ** 2 + 1.5 for a in angles_rad]
    _write_cap(
        pol_cap,
        [
            _DatasetSpec(
                dataset_id="{run1}",
                source_euid="{angle}",
                source_name="Angle",
                values=angles_rad,
                unit_id=2560,  # PASCO radians unit_id
                numeric_cache=True,
                independent_kind="interval",
            ),
            _DatasetSpec(
                dataset_id="{run1}",
                source_euid="{light}",
                source_name="Light Intensity",
                values=intensities,
                unit_id=5376,
                numeric_cache=True,
                independent_kind="interval",
            ),
        ],
        runs={"{run1}": 1},
    )

    report = generate_report(
        str(pol_cap),
        experiment_id="polarization",
        run_id="Run #1",
        axes=("Angle", "Light Intensity"),
    )
    assert report.regression is not None
    assert "Malus" in report.regression.model_name
    assert report.regression.r_squared is not None
    assert report.regression.r_squared > 0.999

    # Multi-sensor .cap with duplicate channel names in same run should disambiguate cleanly
    multi_cap = tmp_path / "multi_gyro.cap"
    _write_cap(
        multi_cap,
        [
            _DatasetSpec("{r1}", "{gyro}", "Angular Velocity", [1.0, 2.0, 3.0], numeric_cache=True),
            _DatasetSpec("{r1}", "{rotary}", "Angular Velocity", [1.1, 2.1, 3.1], numeric_cache=True),
        ],
        runs={"{r1}": 1},
    )
    saved = read_saved_run_data(multi_cap, run_id="Run #1", axes=None)
    assert len(saved.series) == 2

    rc_report = generate_report("sample", experiment_id="rc_circuit")
    assert rc_report.regression is not None
    assert "Exponential" in rc_report.regression.model_name


@pytest.mark.anyio
async def test_stdio_call_capstone_analyze_data() -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "capstone_mcp.server"],
        cwd=str(_REPO_ROOT),
        env={"PYTHONPATH": str(_REPO_ROOT / "src")},
    )
    with anyio.fail_after(30):
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            res = await session.call_tool(
                "capstone_analyze_data",
                {
                    "request": {
                        "action": "integral",
                        "x": [0.0, 2.0, 4.0],
                        "y": [0.0, 4.0, 0.0],
                    },
                },
            )
            assert not res.isError
            assert res.structuredContent is not None
            assert res.structuredContent["details"]["total_area"] == pytest.approx(8.0)

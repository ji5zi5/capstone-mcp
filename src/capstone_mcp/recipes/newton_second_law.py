# Copyright 2026 Capstone MCP contributors.
"""Newton's Second Law & uniform acceleration analysis recipe."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Final

from capstone_mcp.numerics import fit_linear_series, fit_polynomial_series
from capstone_mcp.recipes.base import (
    ExperimentRecipe,
    RecipePhaseResult,
    acquire_paired_from_source,
    default_recipe_setup,
)

if TYPE_CHECKING:
    from capstone_mcp.desktop import Capstone

MIN_QUADRATIC_POINTS: Final[int] = 4


def _analyze_force_vs_accel(merged: dict[str, Any]) -> RecipePhaseResult:
    try:
        fit = fit_linear_series(
            merged["accelerations_mps2"],
            merged["forces_n"],
        )
    except ValueError as exc:
        return RecipePhaseResult(
            phase="analyze", status="failed", message=str(exc),
        )
    details: dict[str, Any] = {
        "analysis_mode": "force_vs_acceleration",
        "effective_mass_kg": round(fit.slope, 6),
        "friction_intercept_n": round(fit.intercept, 6),
        "r_squared": round(fit.r_squared, 6),
        "slope_std_err_kg": (
            None if fit.std_err_slope is None else round(fit.std_err_slope, 6)
        ),
    }
    raw_mass = merged.get("total_mass_kg")
    if raw_mass is not None:
        m_th = float(raw_mass)
        if math.isfinite(m_th) and m_th > 0.0:
            err_pct = abs(fit.slope - m_th) / m_th * 100.0
            details["theoretical_mass_kg"] = m_th
            details["relative_error_percent"] = round(err_pct, 4)
    return RecipePhaseResult(
        phase="analyze",
        status="completed",
        message=(
            f"Fitted F = m*a + f0: mass = {fit.slope:.4f} kg, "
            f"R^2 = {fit.r_squared:.4f}."
        ),
        details=details,
    )


def _analyze_position_time(merged: dict[str, Any]) -> RecipePhaseResult:
    times = [float(t) for t in merged["times_s"]]
    positions = [float(x) for x in merged["positions_m"]]
    if len(times) < MIN_QUADRATIC_POINTS:
        return RecipePhaseResult(
            phase="analyze",
            status="failed",
            message="Position-time quadratic fit requires at least 4 samples.",
        )
    try:
        poly = fit_polynomial_series(times, positions, degree=2)
    except ValueError as exc:
        return RecipePhaseResult(
            phase="analyze", status="failed", message=str(exc),
        )
    c0, c1, c2 = poly.coefficients
    accel = 2.0 * c2
    kin_details: dict[str, Any] = {
        "analysis_mode": "position_time_quadratic",
        "acceleration_mps2": round(accel, 6),
        "initial_velocity_mps": round(c1, 6),
        "initial_position_m": round(c0, 6),
        "r_squared": round(poly.r_squared, 6),
    }
    th_accel_raw = merged.get("theoretical_acceleration_mps2")
    if (
        th_accel_raw is None
        and "net_force_n" in merged
        and "total_mass_kg" in merged
        and float(merged["total_mass_kg"]) > 0.0
    ):
        th_accel_raw = float(merged["net_force_n"]) / float(merged["total_mass_kg"])
    if th_accel_raw is not None:
        a_th = float(th_accel_raw)
        if math.isfinite(a_th) and abs(a_th) > 0.0:
            err_pct = abs(accel - a_th) / abs(a_th) * 100.0
            kin_details["theoretical_acceleration_mps2"] = round(a_th, 6)
            kin_details["relative_error_percent"] = round(err_pct, 4)

    return RecipePhaseResult(
        phase="analyze",
        status="completed",
        message=(
            f"Fitted x(t) quadratic: a = {accel:.4f} m/s^2, "
            f"v0 = {c1:.4f} m/s, R^2 = {poly.r_squared:.4f}."
        ),
        details=kin_details,
    )


class NewtonSecondLawRecipe(ExperimentRecipe):
    """Macro recipe analyzing Newton's 2nd Law (F vs a, and x(t) kinematics)."""

    experiment_id = "newton_second_law"
    title = "Newton's Second Law & Kinematics (뉴턴의 제2법칙 및 등가속도)"
    description = (
        "Analyze F = m*a linear regression across net force and acceleration "
        "trials, or quadratic x(t) = x0 + v0*t + 0.5*a*t^2 kinematics fitting."
    )

    def setup(
        self,
        parameters: dict[str, Any] | None = None,
        app: Capstone | None = None,
    ) -> RecipePhaseResult:
        """Validate dataset/session configuration or report manual setup requirement."""
        return default_recipe_setup(
            parameters,
            app,
            manual_message=(
                "Automatic hardware setup is not implemented. Configure the track "
                "and motion/force sensors manually and supply recorded samples."
            ),
        )

    def acquire(
        self,
        parameters: dict[str, Any] | None = None,
        app: Capstone | None = None,
    ) -> RecipePhaseResult:
        """Validate caller-supplied force/acceleration or position/time arrays."""
        params = parameters or {}
        if "forces_n" in params and "accelerations_mps2" in params:
            forces = [float(f) for f in params["forces_n"]]
            accels = [float(a) for a in params["accelerations_mps2"]]
            if not forces or len(forces) != len(accels):
                return RecipePhaseResult(
                    phase="acquire",
                    status="failed",
                    message="Provide matching forces_n and accelerations_mps2 arrays.",
                )
            return RecipePhaseResult(
                phase="acquire",
                status="completed",
                message=f"Accepted {len(forces)} force-acceleration samples.",
                details={
                    "data": {"forces_n": forces, "accelerations_mps2": accels},
                },
            )
        if "times_s" in params and "positions_m" in params:
            times = [float(t) for t in params["times_s"]]
            pos = [float(x) for x in params["positions_m"]]
            if not times or len(times) != len(pos):
                return RecipePhaseResult(
                    phase="acquire",
                    status="failed",
                    message="Provide matching times_s and positions_m arrays.",
                )
            return RecipePhaseResult(
                phase="acquire",
                status="completed",
                message=f"Accepted {len(times)} position-time samples.",
                details={"data": {"times_s": times, "positions_m": pos}},
            )
        kinematic_mode = str(params.get("analysis_mode", "")).lower() == "kinematics"
        sourced = acquire_paired_from_source(
            params,
            app,
            axis_hints=(
                (("time", "시간"), ("position", "위치"))
                if kinematic_mode
                else (("acceleration", "가속도"), ("force", "힘"))
            ),
            target_keys=(
                ("times_s", "positions_m")
                if kinematic_mode
                else ("accelerations_mps2", "forces_n")
            ),
        )
        if sourced is not None:
            return sourced
        return RecipePhaseResult(
            phase="acquire",
            status="failed",
            message=(
                "Live acquisition is not implemented. Provide forces_n/"
                "accelerations_mps2 or times_s/positions_m; synthetic data is "
                "not generated."
            ),
        )

    def analyze(
        self,
        parameters: dict[str, Any] | None = None,
    ) -> RecipePhaseResult:
        """Run F-a linear mass regression or x(t) quadratic acceleration fit."""
        params = parameters or {}
        merged = {**params.get("data", {}), **params}
        if "forces_n" in merged and "accelerations_mps2" in merged:
            return _analyze_force_vs_accel(merged)
        if "times_s" in merged and "positions_m" in merged:
            return _analyze_position_time(merged)
        return RecipePhaseResult(
            phase="analyze",
            status="failed",
            message=(
                "Missing forces_n/accelerations_mps2 or times_s/positions_m for "
                "Newton's 2nd Law analysis."
            ),
        )

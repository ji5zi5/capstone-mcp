# Copyright 2026 Capstone MCP contributors.
"""RC circuit charging/discharging time-constant analysis recipe."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Final

from capstone_mcp.numerics import fit_exponential_decay
from capstone_mcp.recipes.base import (
    ExperimentRecipe,
    RecipePhaseResult,
    acquire_paired_from_source,
    default_recipe_setup,
)

if TYPE_CHECKING:
    from capstone_mcp.desktop import Capstone

MIN_RC_POINTS: Final[int] = 4


class RCCircuitRecipe(ExperimentRecipe):
    """Macro recipe analyzing RC transient charging and discharging curves."""

    experiment_id = "rc_circuit"
    title = "RC Circuit Transient & Time Constant (RC 회로 충·방전)"
    description = (
        "Exponential transient fitting for RC charging and discharging voltage "
        "curves to extract time constant tau = R*C and cutoff frequency f_c."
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
                "Automatic hardware setup is not implemented. Configure the RC "
                "circuit manually and provide recorded voltage/time data."
            ),
        )

    def acquire(
        self,
        parameters: dict[str, Any] | None = None,
        app: Capstone | None = None,
    ) -> RecipePhaseResult:
        """Validate caller-supplied RC transient time and voltage samples."""
        params = parameters or {}
        if "times_s" in params and "voltages_v" in params:
            times = [float(t) for t in params["times_s"]]
            voltages = [float(v) for v in params["voltages_v"]]
        else:
            sourced = acquire_paired_from_source(
                params,
                app,
                axis_hints=(
                    ("time", "independent_coordinate", "시간"),
                    ("voltage", "전압"),
                ),
                target_keys=("times_s", "voltages_v"),
            )
            if sourced is not None:
                return sourced
            return RecipePhaseResult(
                phase="acquire",
                status="failed",
                message=(
                    "Live acquisition is not implemented. Provide recorded times_s "
                    "and voltages_v; synthetic data is not generated."
                ),
            )
        if (
            len(times) < MIN_RC_POINTS
            or len(times) != len(voltages)
            or not all(math.isfinite(v) for v in (*times, *voltages))
        ):
            return RecipePhaseResult(
                phase="acquire",
                status="failed",
                message="Provide at least 4 matching finite times_s and voltages_v.",
            )
        return RecipePhaseResult(
            phase="acquire",
            status="completed",
            message=f"Accepted {len(times)} caller-provided RC voltage samples.",
            details={
                "data": {"times_s": times, "voltages_v": voltages},
                "points_count": len(times),
            },
        )

    def analyze(
        self,
        parameters: dict[str, Any] | None = None,
    ) -> RecipePhaseResult:
        """Fit RC exponential response and extract time constant tau."""
        params = parameters or {}
        data = params.get("data", {})
        raw_t = params.get("times_s") or data.get("times_s")
        raw_v = params.get("voltages_v") or data.get("voltages_v")
        if not raw_t or not raw_v:
            return RecipePhaseResult(
                phase="analyze",
                status="failed",
                message="Missing times_s or voltages_v for RC circuit analysis.",
            )

        times = [float(t) for t in raw_t]
        voltages = [float(v) for v in raw_v]
        if len(times) != len(voltages) or len(times) < MIN_RC_POINTS:
            return RecipePhaseResult(
                phase="analyze",
                status="failed",
                message="RC analysis requires matching arrays with at least 4 points.",
            )

        mode = str(params.get("mode", data.get("mode", "auto")))
        if mode not in {"auto", "charging", "discharging"}:
            return RecipePhaseResult(
                phase="analyze",
                status="failed",
                message="mode must be 'auto', 'charging', or 'discharging'.",
            )
        inferred_charging = voltages[-1] > voltages[0]
        is_charging = inferred_charging if mode == "auto" else (mode == "charging")
        with_offset = bool(
            params.get(
                "with_offset",
                is_charging or min(voltages) <= 0.0,
            ),
        )

        try:
            fit = fit_exponential_decay(times, voltages, with_offset=with_offset)
        except ValueError as exc:
            return RecipePhaseResult(
                phase="analyze",
                status="failed",
                message=str(exc),
            )
        if fit.tau is None or fit.tau <= 0.0:
            return RecipePhaseResult(
                phase="analyze",
                status="failed",
                message=(
                    "Fitted exponential rate is non-negative; cannot derive a "
                    "decay/relaxation time constant tau."
                ),
            )

        tau_exp = fit.tau
        cutoff_hz = 1.0 / (2.0 * math.pi * tau_exp)
        details: dict[str, Any] = {
            "mode": "charging" if is_charging else "discharging",
            "points_count": fit.count,
            "time_constant_tau_s": round(tau_exp, 8),
            "half_life_s": round(tau_exp * math.log(2.0), 8),
            "cutoff_frequency_hz": round(cutoff_hz, 6),
            "asymptote_offset_v": round(fit.offset, 6),
            "amplitude_at_start_v": round(fit.amplitude_at_start, 6),
            "rate_per_s": round(fit.rate, 8),
            "r_squared": round(fit.r_squared, 6),
            "rmse_v": round(fit.rmse, 6),
        }

        r_raw = params.get("resistance_ohm") or data.get("resistance_ohm")
        c_raw = params.get("capacitance_f") or data.get("capacitance_f")
        if r_raw is not None and c_raw is not None:
            resistance = float(r_raw)
            capacitance = float(c_raw)
            if (
                math.isfinite(resistance)
                and math.isfinite(capacitance)
                and resistance > 0.0
                and capacitance > 0.0
            ):
                tau_theory = resistance * capacitance
                err_pct = abs(tau_exp - tau_theory) / tau_theory * 100.0
                details["tau_theoretical_s"] = round(tau_theory, 8)
                details["relative_error_percent"] = round(err_pct, 4)

        return RecipePhaseResult(
            phase="analyze",
            status="completed",
            message=(
                f"Fitted RC {details['mode']} curve: tau = {tau_exp:.5g} s "
                f"(f_c = {cutoff_hz:.3f} Hz, R^2 = {fit.r_squared:.4f})."
            ),
            details=details,
        )

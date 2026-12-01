# Copyright 2026 Capstone MCP contributors.
"""Momentum & kinetic energy conservation collision/impulse analysis recipe."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Final

from capstone_mcp.numerics import compute_integral
from capstone_mcp.recipes.base import (
    ExperimentRecipe,
    RecipePhaseResult,
    acquire_paired_from_source,
    default_recipe_setup,
)

if TYPE_CHECKING:
    from capstone_mcp.desktop import Capstone

MOMENTUM_EPSILON: Final[float] = 1e-12
ELASTIC_TOLERANCE: Final[float] = 0.05
STUCK_VELOCITY_EPSILON: Final[float] = 1e-4
COLLISION_KEYS: Final = (
    "mass1_kg",
    "mass2_kg",
    "v1_initial_mps",
    "v2_initial_mps",
    "v1_final_mps",
    "v2_final_mps",
)


def _as_float_list(value: object) -> list[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [float(value)]
    if isinstance(value, list):
        return [float(v) for v in value]
    msg = "Expected numeric scalar or list for collision parameters."
    raise TypeError(msg)


def _classify_collision(
    velocities: tuple[float, float, float, float],
    energies: tuple[float, float],
) -> tuple[str, float | None]:
    v1_i, v2_i, v1_f, v2_f = velocities
    ke_i, ke_f = energies
    rel_in = v1_i - v2_i
    restitution = (
        abs(v2_f - v1_f) / abs(rel_in) if abs(rel_in) > MOMENTUM_EPSILON else None
    )
    if ke_i <= MOMENTUM_EPSILON and ke_f > MOMENTUM_EPSILON:
        return "explosion", restitution
    if ke_f > ke_i * (1.0 + ELASTIC_TOLERANCE):
        return "superelastic_or_explosion", restitution
    if abs(v1_f - v2_f) <= STUCK_VELOCITY_EPSILON:
        return "perfectly_inelastic", restitution
    if restitution is not None and abs(1.0 - restitution) <= ELASTIC_TOLERANCE:
        return "elastic", restitution
    return "inelastic", restitution


def _evaluate_trial(
    idx: int,
    params: tuple[float, float, float, float, float, float],
) -> dict[str, Any]:
    m1, m2, v1_i, v2_i, v1_f, v2_f = params
    if not all(math.isfinite(x) for x in params):
        msg = "Collision values must all be finite."
        raise ValueError(msg)
    if m1 <= 0.0 or m2 <= 0.0:
        msg = "Cart masses mass1_kg and mass2_kg must be positive."
        raise ValueError(msg)
    p_i = m1 * v1_i + m2 * v2_i
    p_f = m1 * v1_f + m2 * v2_f
    delta_p = p_f - p_i
    p_scale = max(abs(p_i), abs(m1 * v1_i) + abs(m2 * v2_i))
    p_err_pct = (
        (abs(delta_p) / p_scale * 100.0) if p_scale > MOMENTUM_EPSILON else None
    )
    ke_i = 0.5 * m1 * v1_i * v1_i + 0.5 * m2 * v2_i * v2_i
    ke_f = 0.5 * m1 * v1_f * v1_f + 0.5 * m2 * v2_f * v2_f
    ke_loss_pct = (
        ((ke_i - ke_f) / ke_i * 100.0) if ke_i > MOMENTUM_EPSILON else None
    )
    kind, e_coeff = _classify_collision((v1_i, v2_i, v1_f, v2_f), (ke_i, ke_f))
    return {
        "trial": idx + 1,
        "collision_type": kind,
        "p_initial_kg_m_s": round(p_i, 6),
        "p_final_kg_m_s": round(p_f, 6),
        "delta_p_kg_m_s": round(delta_p, 6),
        "momentum_error_percent": (
            None if p_err_pct is None else round(p_err_pct, 4)
        ),
        "ke_initial_j": round(ke_i, 6),
        "ke_final_j": round(ke_f, 6),
        "ke_loss_percent": None if ke_loss_pct is None else round(ke_loss_pct, 4),
        "restitution_e": None if e_coeff is None else round(e_coeff, 4),
    }


def _evaluate_collision_trials(merged: dict[str, Any]) -> list[dict[str, Any]]:
    m1s = _as_float_list(merged["mass1_kg"])
    m2s = _as_float_list(merged["mass2_kg"])
    v1is = _as_float_list(merged["v1_initial_mps"])
    v2is = _as_float_list(merged["v2_initial_mps"])
    v1fs = _as_float_list(merged["v1_final_mps"])
    v2fs = _as_float_list(merged["v2_final_mps"])
    lengths = {len(m1s), len(m2s), len(v1is), len(v2is), len(v1fs), len(v2fs)}
    if len(lengths) != 1 or next(iter(lengths)) == 0:
        msg = "All collision mass/velocity inputs must share one length."
        raise ValueError(msg)
    return [
        _evaluate_trial(idx, row)
        for idx, row in enumerate(
            zip(m1s, m2s, v1is, v2is, v1fs, v2fs, strict=True),
        )
    ]


class MomentumConservationRecipe(ExperimentRecipe):
    """Macro recipe analyzing two-body collisions, explosions, and force impulse."""

    experiment_id = "momentum_conservation"
    title = "Conservation of Momentum & Collisions (운동량 보존 및 충돌)"
    description = (
        "Compute initial and final total momentum, percent momentum deviation, "
        "kinetic energy loss, restitution coefficient, and optional force impulse."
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
                "Automatic hardware setup is not implemented. Perform collision "
                "trials manually and supply recorded masses/velocities or force data."
            ),
        )

    def acquire(
        self,
        parameters: dict[str, Any] | None = None,
        app: Capstone | None = None,
    ) -> RecipePhaseResult:
        """Validate caller-supplied collision velocities or force-time samples."""
        params = parameters or {}
        if all(k in params for k in COLLISION_KEYS):
            return RecipePhaseResult(
                phase="acquire",
                status="completed",
                message="Accepted collision mass and velocity measurements.",
                details={"data": {k: params[k] for k in COLLISION_KEYS}},
            )
        if "times_s" in params and "forces_n" in params:
            times = [float(t) for t in params["times_s"]]
            forces = [float(f) for f in params["forces_n"]]
            if not times or len(times) != len(forces):
                return RecipePhaseResult(
                    phase="acquire",
                    status="failed",
                    message="Provide matching nonempty times_s and forces_n arrays.",
                )
            return RecipePhaseResult(
                phase="acquire",
                status="completed",
                message=f"Accepted {len(times)} force-time samples for impulse.",
                details={"data": {"times_s": times, "forces_n": forces}},
            )
        sourced = acquire_paired_from_source(
            params,
            app,
            axis_hints=(
                ("time", "independent_coordinate", "시간"),
                ("force", "힘"),
            ),
            target_keys=("times_s", "forces_n"),
        )
        if sourced is not None:
            return sourced
        return RecipePhaseResult(
            phase="acquire",
            status="failed",
            message=(
                "Live acquisition is not implemented. Provide collision masses/"
                "velocities or times_s/forces_n; synthetic data is not generated."
            ),
        )

    def analyze(
        self,
        parameters: dict[str, Any] | None = None,
    ) -> RecipePhaseResult:
        """Evaluate total momentum, KE loss, restitution, and optional impulse."""
        params = parameters or {}
        merged = {**params.get("data", {}), **params}
        impulse_details: dict[str, Any] | None = None

        if "times_s" in merged and "forces_n" in merged:
            try:
                integral = compute_integral(merged["times_s"], merged["forces_n"])
            except ValueError as exc:
                return RecipePhaseResult(
                    phase="analyze", status="failed", message=str(exc),
                )
            impulse_details = {
                "impulse_n_s": round(integral.total_area, 6),
                "abs_impulse_n_s": round(integral.abs_area, 6),
                "duration_s": round(integral.x_end - integral.x_start, 6),
            }

        if not all(k in merged for k in COLLISION_KEYS):
            if impulse_details is not None:
                return RecipePhaseResult(
                    phase="analyze",
                    status="completed",
                    message=(
                        f"Computed collision impulse J = "
                        f"{impulse_details['impulse_n_s']:.4f} N*s."
                    ),
                    details={"impulse_analysis": impulse_details},
                )
            return RecipePhaseResult(
                phase="analyze",
                status="failed",
                message="Missing collision mass/velocity or force-time parameters.",
            )

        try:
            trials = _evaluate_collision_trials(merged)
        except (TypeError, ValueError) as exc:
            return RecipePhaseResult(
                phase="analyze", status="failed", message=str(exc),
            )

        details: dict[str, Any] = (
            dict(trials[0]) if len(trials) == 1 else {"trials": trials}
        )
        if impulse_details is not None:
            details["impulse_analysis"] = impulse_details
        first = trials[0]
        return RecipePhaseResult(
            phase="analyze",
            status="completed",
            message=(
                f"Analyzed {len(trials)} trial(s): "
                f"P_i={first['p_initial_kg_m_s']:.4f}, "
                f"P_f={first['p_final_kg_m_s']:.4f} kg*m/s "
                f"({first['collision_type']})."
            ),
            details=details,
        )

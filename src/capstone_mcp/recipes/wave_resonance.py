# Copyright 2026 Capstone MCP contributors.
"""Wave & air-column resonance analysis recipe powered by FFT/DFT spectrum."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Final

from capstone_mcp.numerics import compute_power_spectrum
from capstone_mcp.recipes.base import (
    ExperimentRecipe,
    RecipePhaseResult,
    acquire_paired_from_source,
    default_recipe_setup,
)

if TYPE_CHECKING:
    from capstone_mcp.desktop import Capstone

SPEED_OF_SOUND_0C_MPS: Final[float] = 331.3
TEMP_COEFF_MPS_PER_C: Final[float] = 0.606
CLOSED_PIPE_FACTOR: Final[float] = 4.0
OPEN_PIPE_FACTOR: Final[float] = 2.0


def _extract_fft_peaks(
    merged: dict[str, Any],
) -> tuple[list[float], float, dict[str, Any]]:
    top_peaks = int(merged.get("top_peaks", 5))
    window = str(merged.get("window", "hann"))
    if window not in {"hann", "rectangular"}:
        msg = "window must be 'hann' or 'rectangular'."
        raise ValueError(msg)
    spec = compute_power_spectrum(
        [float(t) for t in merged["times_s"]],
        [float(v) for v in merged["values"]],
        window="hann" if window == "hann" else "rectangular",
        top_peaks=top_peaks,
    )
    positive_peaks = [p for p in spec.peaks if p.frequency_hz > 0.0]
    if not positive_peaks:
        msg = "No positive-frequency spectral peak found in signal."
        raise ValueError(msg)
    fft_details: dict[str, Any] = {
        "source_mode": "time_series_fft",
        "sample_rate_hz": round(spec.sample_rate_hz, 4),
        "frequency_resolution_hz": round(spec.frequency_resolution_hz, 6),
        "peaks": [
            {
                "frequency_hz": round(p.frequency_hz, 4),
                "amplitude": round(p.amplitude, 6),
                "power_fraction": round(p.power_fraction, 6),
            }
            for p in positive_peaks
        ],
    }
    return (
        sorted(p.frequency_hz for p in positive_peaks),
        positive_peaks[0].frequency_hz,
        fft_details,
    )


def _extract_resonant_frequencies(
    merged: dict[str, Any],
) -> tuple[list[float], float, dict[str, Any]]:
    if merged.get("times_s") is not None and merged.get("values") is not None:
        return _extract_fft_peaks(merged)
    if merged.get("frequencies_hz"):
        peak_freqs = sorted(float(f) for f in merged["frequencies_hz"])
        if any(not math.isfinite(f) or f <= 0.0 for f in peak_freqs):
            msg = "frequencies_hz must contain positive finite values."
            raise ValueError(msg)
        return peak_freqs, peak_freqs[0], {"source_mode": "resonant_frequencies"}
    msg = "Provide times_s + values or frequencies_hz for analysis."
    raise ValueError(msg)


def _add_pipe_acoustics(
    details: dict[str, Any],
    merged: dict[str, Any],
    fundamental_hz: float,
    tube_type: str,
) -> None:
    length_raw = merged.get("tube_length_m")
    if length_raw is None:
        return
    length_m = float(length_raw)
    if not math.isfinite(length_m) or length_m <= 0.0:
        msg = "tube_length_m must be finite and strictly positive."
        raise ValueError(msg)
    factor = (
        CLOSED_PIPE_FACTOR if tube_type == "closed_one_end" else OPEN_PIPE_FACTOR
    )
    wavelength_m = factor * length_m
    speed_mps = fundamental_hz * wavelength_m
    details["tube_length_m"] = length_m
    details["fundamental_wavelength_m"] = round(wavelength_m, 6)
    details["speed_of_sound_exp_mps"] = round(speed_mps, 3)

    temp_raw = merged.get("temperature_c")
    if temp_raw is not None:
        temp_c = float(temp_raw)
        if math.isfinite(temp_c):
            v_th = SPEED_OF_SOUND_0C_MPS + TEMP_COEFF_MPS_PER_C * temp_c
            err_pct = abs(speed_mps - v_th) / v_th * 100.0
            details["temperature_c"] = temp_c
            details["speed_of_sound_theory_mps"] = round(v_th, 3)
            details["relative_error_percent"] = round(err_pct, 4)


class WaveResonanceRecipe(ExperimentRecipe):
    """Macro recipe for acoustic resonance, standing-wave harmonics, and FFT peaks."""

    experiment_id = "wave_resonance"
    title = "Air-Column & Acoustic Wave Resonance (기주공명 및 정상파 FFT)"
    description = (
        "Extract dominant harmonic frequencies via Hann-windowed FFT/DFT, verify "
        "open/closed pipe overtone ratios, and compute wavelength & sound speed."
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
                "Automatic hardware setup is not implemented. Configure the wave "
                "apparatus manually and provide recorded waveform or frequency data."
            ),
        )

    def acquire(
        self,
        parameters: dict[str, Any] | None = None,
        app: Capstone | None = None,
    ) -> RecipePhaseResult:
        """Validate caller-supplied waveform or harmonic resonance frequencies."""
        params = parameters or {}
        if "times_s" in params and "values" in params:
            times = [float(t) for t in params["times_s"]]
            values = [float(v) for v in params["values"]]
            if not times or len(times) != len(values) or not all(
                math.isfinite(v) for v in (*times, *values)
            ):
                return RecipePhaseResult(
                    phase="acquire",
                    status="failed",
                    message="Provide nonempty matching finite times_s and values.",
                )
            return RecipePhaseResult(
                phase="acquire",
                status="completed",
                message=f"Accepted {len(times)} waveform samples.",
                details={
                    "data": {"times_s": times, "values": values},
                    "points_count": len(times),
                },
            )
        if "frequencies_hz" in params:
            freqs = [float(f) for f in params["frequencies_hz"]]
            if not freqs or not all(math.isfinite(f) and f > 0.0 for f in freqs):
                return RecipePhaseResult(
                    phase="acquire",
                    status="failed",
                    message="Provide nonempty positive finite frequencies_hz.",
                )
            return RecipePhaseResult(
                phase="acquire",
                status="completed",
                message=f"Accepted {len(freqs)} measured resonance frequencies.",
                details={
                    "data": {"frequencies_hz": freqs},
                    "points_count": len(freqs),
                },
            )
        sourced = acquire_paired_from_source(
            params,
            app,
            axis_hints=(
                ("time", "independent_coordinate", "시간"),
                ("sound intensity", "sound", "voltage", "소리", "전압", "진폭"),
            ),
            target_keys=("times_s", "values"),
        )
        if sourced is not None:
            return sourced
        return RecipePhaseResult(
            phase="acquire",
            status="failed",
            message=(
                "Live acquisition is not implemented. Provide recorded times_s/"
                "values or frequencies_hz; synthetic data is not generated."
            ),
        )

    def analyze(
        self,
        parameters: dict[str, Any] | None = None,
    ) -> RecipePhaseResult:
        """Analyze waveform FFT peaks or resonant frequencies for pipe harmonics."""
        params = parameters or {}
        merged = {**params.get("data", {}), **params}
        tube_type = str(merged.get("tube_type", "closed_one_end"))
        if tube_type not in {"closed_one_end", "open_both_ends"}:
            return RecipePhaseResult(
                phase="analyze",
                status="failed",
                message="tube_type must be 'closed_one_end' or 'open_both_ends'.",
            )

        details: dict[str, Any] = {"tube_type": tube_type}
        try:
            peak_freqs, dominant_hz, source_meta = _extract_resonant_frequencies(merged)
            details.update(source_meta)
            fundamental_hz = float(merged.get("fundamental_hz") or peak_freqs[0])
            harmonic_ratios = [round(f / fundamental_hz, 3) for f in peak_freqs]
            details["dominant_frequency_hz"] = round(dominant_hz, 4)
            details["fundamental_frequency_hz"] = round(fundamental_hz, 4)
            details["harmonic_ratios"] = harmonic_ratios
            _add_pipe_acoustics(details, merged, fundamental_hz, tube_type)
        except ValueError as exc:
            return RecipePhaseResult(
                phase="analyze", status="failed", message=str(exc),
            )

        return RecipePhaseResult(
            phase="analyze",
            status="completed",
            message=(
                f"Identified resonance f1 = {fundamental_hz:.3f} Hz "
                f"(ratios={harmonic_ratios})."
            ),
            details=details,
        )

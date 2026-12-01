# Copyright 2026 Capstone MCP contributors.
"""Physics Experiment Automation Macro Engine recipes."""

from capstone_mcp.recipes.adiabatic_gas import AdiabaticGasRecipe
from capstone_mcp.recipes.base import (
    REGISTRY,
    ExperimentMacroResult,
    ExperimentRecipe,
    RecipeAction,
    RecipePhase,
    RecipePhaseResult,
    RecipeRegistry,
    get_recipe,
    list_recipes,
    register_recipe,
    run_experiment_macro,
)
from capstone_mcp.recipes.forced_oscillation import ForcedOscillationRecipe
from capstone_mcp.recipes.momentum_conservation import MomentumConservationRecipe
from capstone_mcp.recipes.newton_second_law import NewtonSecondLawRecipe
from capstone_mcp.recipes.photoelectric import PhotoelectricEffectRecipe
from capstone_mcp.recipes.polarization import PolarizationRecipe
from capstone_mcp.recipes.rc_circuit import RCCircuitRecipe
from capstone_mcp.recipes.rlc_resonance import RLCResonanceRecipe
from capstone_mcp.recipes.slit_diffraction import SlitDiffractionRecipe
from capstone_mcp.recipes.wave_resonance import WaveResonanceRecipe

# Register the 10 canonical physics experiment recipes
register_recipe(
    PhotoelectricEffectRecipe(),
    aliases=["photoelectric", "photoelectric_effect"],
)
register_recipe(
    RLCResonanceRecipe(),
    aliases=["rlc", "rlc_resonance"],
)
register_recipe(
    ForcedOscillationRecipe(),
    aliases=["forced_oscillation", "forced_harmonic_oscillation"],
)
register_recipe(
    AdiabaticGasRecipe(),
    aliases=["adiabatic", "adiabatic_gas", "heat_engine"],
)
register_recipe(
    SlitDiffractionRecipe(),
    aliases=["slit", "slit_diffraction", "diffraction"],
)
register_recipe(
    PolarizationRecipe(),
    aliases=["malus", "polarization", "polarization_light"],
)
register_recipe(
    RCCircuitRecipe(),
    aliases=["rc", "rc_time_constant"],
)
register_recipe(
    WaveResonanceRecipe(),
    aliases=["air_column_resonance", "standing_wave", "fft_resonance"],
)
register_recipe(
    MomentumConservationRecipe(),
    aliases=["collision", "conservation_of_momentum"],
)
register_recipe(
    NewtonSecondLawRecipe(),
    aliases=["newton_2nd_law", "atwood", "kinematics_acceleration"],
)

__all__ = [
    "REGISTRY",
    "AdiabaticGasRecipe",
    "ExperimentMacroResult",
    "ExperimentRecipe",
    "ForcedOscillationRecipe",
    "MomentumConservationRecipe",
    "NewtonSecondLawRecipe",
    "PhotoelectricEffectRecipe",
    "PolarizationRecipe",
    "RCCircuitRecipe",
    "RLCResonanceRecipe",
    "RecipeAction",
    "RecipePhase",
    "RecipePhaseResult",
    "RecipeRegistry",
    "SlitDiffractionRecipe",
    "WaveResonanceRecipe",
    "get_recipe",
    "list_recipes",
    "register_recipe",
    "run_experiment_macro",
]

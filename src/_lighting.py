"""Common camera scale and display lighting for both renderers."""

RADIUS_KM = 1737.4
ORTHO_SCALE = 2.1
MESH_SEGMENTS = 256
MESH_RINGS = 128
CRESCENT_SUN_ENERGY = 10.0
FULL_SUN_ENERGY = 3.5
WORLD_STRENGTH = 0.38


def sunlight_energy(illuminated_fraction):
    """Display tuning: retain crescents and reduce glare on fuller disks.

    This is artistic brightness compensation, not varying physical solar flux.
    Smoothstep avoids abrupt changes between frames and treats waxing/waning alike.
    """
    blend = max(0.0, min(1.0, (illuminated_fraction - 0.2) / 0.8))
    blend = blend * blend * (3 - 2 * blend)
    return CRESCENT_SUN_ENERGY + (FULL_SUN_ENERGY - CRESCENT_SUN_ENERGY) * blend

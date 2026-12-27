"""Private Blender entry point, launched by the Python API in a fresh process.

Keep astronomy out of this module: the JSON state already contains the viewing
and lighting directions. Blender supplies its own bpy, mathutils and NumPy.
"""

import argparse
import importlib.util
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Matrix, Vector
import numpy as np

# The launcher keeps the caller's virtual environment out of Blender's lookup.
# Load the sibling package only after Blender's NumPy to avoid ABI conflicts.
# Its source directory is named src in a checkout and moon_phase_render when installed.
spec = importlib.util.spec_from_file_location(
    "moon_phase_render", Path(__file__).resolve().with_name("__init__.py"),
)
package = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = package
spec.loader.exec_module(package)
from moon_phase_render.assets import (
    DEFAULT_ELEVATION_SIZE, DEFAULT_MAP_SIZE, ELEVATIONS, PROFILES,
    get_profile, resolve_assets_dir,
)
from moon_phase_render.lunar_state import validate_state
from moon_phase_render.limits import DEFAULT_WIDTH, validate_width

RADIUS_KM = 1737.4
ORTHO_SCALE = 2.1
MESH_SEGMENTS = 256
MESH_RINGS = 128
SAMPLES = 16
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


def load_map(directory, name, color_space):
    """Color is sRGB; elevation is numeric data and must bypass gamma conversion."""
    print(f"Loading surface map: {name}", flush=True)
    image = bpy.data.images.load(str(directory / name))
    image.colorspace_settings.name = color_space
    width, height = image.size
    print(f"Surface map loaded: {name} ({width} x {height})", flush=True)
    if not height or width != 2 * height:
        raise ValueError(f"Expected a 2:1 global map for {name}")
    return image


def load_elevation(directory, name):
    """Read signed kilometres into an array, then release the temporary image."""
    image = load_map(directory, name, "Non-Color")
    if not image.is_float:
        raise ValueError("The elevation map must contain signed floating-point kilometres")
    width, height = image.size
    print(f"Reading elevation pixels: {name} ({width} x {height})", flush=True)
    pixels = np.empty(width * height * 4, np.float32)
    image.pixels.foreach_get(pixels)
    # Blender exposes all images as RGBA; the DEM's scalar height is in red.
    elevation = pixels.reshape(height, width, 4)[:, :, 0].copy()
    bpy.data.images.remove(image)
    if not (-15 < elevation.min() < -1 and 1 < elevation.max() < 15):
        raise ValueError("Expected signed lunar elevations in kilometres")
    return elevation


def sample_elevation(elevation, x, y):
    """Bilinear interpolation, wrapping longitude and clamping latitude."""
    height, width = elevation.shape
    y = np.clip(y, 0, height - 1)
    i, j = np.floor(x).astype(int), np.floor(y).astype(int)
    a, b = x - i, y - j

    def row(k):
        return (1 - a) * elevation[k, i % width] + a * elevation[k, (i + 1) % width]

    return (1 - b) * row(j) + b * row(np.minimum(j + 1, height - 1))


def create_moon(directory, profile):
    """Displace broad terrain on the mesh and keep finer relief in bump normals."""
    elevation = load_elevation(directory, profile.elevation.name)
    height, width = elevation.shape
    print(f"Building Moon terrain mesh ({MESH_SEGMENTS} segments, {MESH_RINGS} rings)", flush=True)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=MESH_SEGMENTS, ring_count=MESH_RINGS)
    moon = bpy.context.object
    moon.name = "Moon"
    mesh = moon.data

    # Work in arrays rather than a Python loop over vertices. The sphere's +X
    # direction is longitude zero, and +Z is lunar north, matching the state.
    xyz = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get("co", xyz)
    positions = xyz.reshape(-1, 3)
    u = (0.5 + np.arctan2(positions[:, 1], positions[:, 0]) / (2 * np.pi)) * width - 0.5
    v = np.clip((0.5 + np.arcsin(positions[:, 2].clip(-1, 1)) / np.pi) * height - 0.5,
                0, height - 1)

    # Average nine nearby samples so this relatively coarse mesh represents
    # broad relief. One scene unit is one lunar radius, hence the km conversion.
    # Keep the smoothing radius constant in degrees across DEM resolutions.
    step = 6 * width / 5760
    relief = sum(sample_elevation(elevation, u + dx, v + dy)
                 for dx in (-step, 0, step) for dy in (-step, 0, step)) / 9
    positions *= (1 + relief / RADIUS_KM)[:, None]
    mesh.vertices.foreach_set("co", xyz)
    mesh.update()
    bpy.ops.object.shade_smooth()

    print("Creating surface material and bump mapping", flush=True)
    material = bpy.data.materials.new("Lunar terrain")
    # Blender 5+ creates shader node trees automatically; use_nodes is deprecated.
    if material.node_tree is None:
        material.use_nodes = True
    mesh.materials.append(material)
    tree = material.node_tree
    tree.nodes.clear()
    color = tree.nodes.new("ShaderNodeTexImage")
    color.image = load_map(directory, profile.color.name, "sRGB")
    terrain = tree.nodes.new("ShaderNodeTexImage")
    terrain.image = load_map(directory, profile.elevation.name, "Non-Color")
    bump = tree.nodes.new("ShaderNodeBump")
    bump.inputs["Distance"].default_value = 1 / RADIUS_KM
    diffuse = tree.nodes.new("ShaderNodeBsdfDiffuse")
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(color.outputs["Color"], diffuse.inputs["Color"])
    tree.links.new(terrain.outputs["Color"], bump.inputs["Height"])
    tree.links.new(bump.outputs["Normal"], diffuse.inputs["Normal"])
    tree.links.new(diffuse.outputs[0], output.inputs["Surface"])
    # Bump mapping affects lighting normals, not geometry: only the displaced
    # mesh can cast terrain shadows or change the silhouette.
    return moon


def configure_scene(width, transparent):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = SAMPLES
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 0
    limit = scene.render.bl_rna.properties["resolution_x"]
    if not limit.hard_min <= width <= limit.hard_max:
        raise ValueError(f"This Blender version supports image widths {limit.hard_min}–{limit.hard_max}")
    scene.render.resolution_x = width
    scene.render.resolution_y = width
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = transparent
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    scene.view_settings.view_transform = "Standard"

    scene.world = bpy.data.worlds.new("Space")
    scene.world.color = (0, 0, 0)
    if scene.world.node_tree is None:
        scene.world.use_nodes = True
    tree = scene.world.node_tree
    background = tree.nodes["Background"]
    background.inputs["Color"].default_value = (0.05, 0.05, 0.05, 1)
    # World shaders still illuminate a scene when film is transparent. Set the
    # fill explicitly to retain a visible night side without washing out shadows.
    # This is an appearance setting, not a physical Earthshine simulation.
    background.inputs["Strength"].default_value = WORLD_STRENGTH
    if not transparent:
        scene.render.dither_intensity = 0
        # Camera rays see pure black; illumination rays keep the same gray fill.
        # This makes black and transparent renders comparable on a black canvas.
        ray = tree.nodes.new("ShaderNodeLightPath")
        mix = tree.nodes.new("ShaderNodeMixRGB")
        mix.inputs[1].default_value = background.inputs["Color"].default_value
        mix.inputs[2].default_value = (0, 0, 0, 1)
        tree.links.new(ray.outputs["Is Camera Ray"], mix.inputs[0])
        tree.links.new(mix.outputs["Color"], background.inputs["Color"])
    return scene


def add_camera(scene, earth_direction, camera_up):
    """Build a right-handed camera basis without applying libration twice."""
    bpy.ops.object.camera_add(location=5 * earth_direction)
    camera = scene.camera = bpy.context.object
    right = camera_up.cross(earth_direction).normalized()
    up = earth_direction.cross(right).normalized()
    # Blender looks down local -Z; local +Y is the supplied sky-north direction.
    camera.rotation_euler = Matrix((right, up, earth_direction)).transposed().to_euler()
    camera.data.type = "ORTHO"
    # A diameter of 2 within a 2.1-unit square leaves about 2.4% margin per side.
    # Earth distance stays in the state; this fitted view has fixed image size.
    camera.data.ortho_scale = ORTHO_SCALE
    return camera


def add_sun(direction, illuminated_fraction):
    bpy.ops.object.light_add(type="SUN")
    sun = bpy.context.object
    # Light travels toward the Moon, opposite its Moon-to-Sun state vector.
    sun.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
    sun.data.energy = sunlight_energy(illuminated_fraction)
    sun.data.angle = math.radians(0.53)
    return sun


def main(argv=None):
    if argv is None:
        argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--assets-dir", type=Path)
    parser.add_argument("--map-size", choices=tuple(PROFILES), default=DEFAULT_MAP_SIZE)
    parser.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    parser.add_argument("--transparent-background", choices=("true", "false"), default="true")
    parser.add_argument("--elevation-size", choices=(DEFAULT_ELEVATION_SIZE, *ELEVATIONS), default=DEFAULT_ELEVATION_SIZE)
    options = parser.parse_args(argv)
    try:
        validate_width(options.width)
    except ValueError as exc:
        parser.error(str(exc))
    directory = resolve_assets_dir(options.assets_dir, map_size=options.map_size, elevation_size=options.elevation_size)
    profile = get_profile(options.map_size, options.elevation_size)
    with options.state.expanduser().open(encoding="utf-8") as handle:
        state = validate_state(json.load(handle))
    output = options.output.expanduser().resolve()
    if output.suffix.lower() != ".png":
        parser.error("output must have a .png extension")
    output.parent.mkdir(parents=True, exist_ok=True)
    print(f"Configuring Blender scene ({options.width} x {options.width}, CPU, {SAMPLES} samples)", flush=True)
    scene = configure_scene(options.width, options.transparent_background == "true")
    create_moon(directory, profile)
    print("Positioning camera and sunlight from Moon state", flush=True)
    add_camera(scene, Vector(state["earth_direction"]), Vector(state["camera_up"]))
    add_sun(Vector(state["sun_direction"]), state["illumination_fraction"])
    scene.render.filepath = str(output)
    print(f"Rendering {options.width} x {options.width} PNG ({SAMPLES} samples); Blender progress follows", flush=True)
    bpy.ops.render.render(write_still=True)
    print("Blender render and PNG write finished", flush=True)


if __name__ == "__main__":
    main()

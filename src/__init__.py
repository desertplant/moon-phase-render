"""Local Moon rendering with NumPy by default and optional Blender support."""

from .api import RenderError, RenderResult, render_image, render_moon, render_state, write_state
from .assets import AssetDownloadError, cache_info, clear_assets, setup_assets
from .lunar_state import calculate_state

__version__ = "0.4.0"
__all__ = ["calculate_state", "write_state", "render_image", "render_moon", "render_state", "setup_assets",
           "RenderResult", "RenderError", "AssetDownloadError", "cache_info", "clear_assets"]

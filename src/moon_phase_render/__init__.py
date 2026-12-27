"""Moon rendering with automatic map downloads and a reusable cache."""

from .api import RenderError, RenderResult, render_moon, render_state, write_state
from .assets import AssetDownloadError, cache_info, clear_assets, setup_assets
from .lunar_state import calculate_state

__version__ = "0.3.1"
__all__ = ["calculate_state", "write_state", "render_moon", "render_state", "setup_assets",
           "RenderResult", "RenderError", "AssetDownloadError", "cache_info", "clear_assets"]

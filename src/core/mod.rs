//! Lunar geometry and CPU rendering shared by the standalone CLI and Python.
mod state;
pub use state::{calculate_state, Coordinates, SkyInfo, State};
mod maps;
pub use maps::{Asset, Maps, MANIFEST};
mod render;

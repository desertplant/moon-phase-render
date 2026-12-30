//! Lunar geometry and CPU rendering shared by the standalone CLI and Python.
mod state;
pub use state::{calculate_state, Coordinates, State};
mod maps;
pub use maps::{Maps, Asset, MANIFEST};
mod render;

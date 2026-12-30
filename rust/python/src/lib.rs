//! Optional abi3 module. No Python objects are touched while rendering.
use moon_phase_render::{calculate_state, Maps, State};
use pyo3::{exceptions::{PyRuntimeError,PyValueError}, prelude::*, types::PyBytes};
use std::fs::File;
use std::path::PathBuf;

#[pyfunction]
fn state_json(date: &str, location: Option<[f64;2]>) -> PyResult<String> {
    let state = calculate_state(Some(date),location).map_err(|e|PyValueError::new_err(format!("{e:#}")))?;
    serde_json::to_string(&state).map_err(|e|PyRuntimeError::new_err(e.to_string()))
}

#[pyfunction]
fn render<'py>(py: Python<'py>, state: &str, width: usize, color: PathBuf,
    elevation: PathBuf, transparent: bool, output: Option<PathBuf>) -> PyResult<Option<Bound<'py,PyBytes>>> {
    let state: State = serde_json::from_str(state).map_err(|e| PyValueError::new_err(e.to_string()))?;
    let pixels = py.detach(move || {
        let maps = Maps::open(&color,&elevation)?;
        if let Some(path) = output {
            maps.render_png(&state,width,transparent,File::create(path)?)?;
            Ok(None)
        } else {
            maps.render_rgba(&state,width,transparent).map(Some)
        }
    }).map_err(|e| PyRuntimeError::new_err(format!("{e:#}")))?;
    Ok(pixels.map(|bytes| PyBytes::new(py,&bytes)))
}

#[pymodule]
fn moon_phase_render_rust(m: &Bound<'_,PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(state_json,m)?)?;
    m.add_function(wrap_pyfunction!(render,m)?)?;
    Ok(())
}

//! CPython stable-ABI adapter. Expensive work runs without the interpreter lock.
use crate::{
    cache, calculate_state,
    output::{self, Disk, Output},
    scene::{self, Design},
    State,
};
use anyhow::{ensure, Result};
use pyo3::{
    exceptions::{PyFileExistsError, PyFileNotFoundError, PyOSError, PyRuntimeError, PyValueError},
    prelude::*,
    types::PyBytes,
};

use std::path::PathBuf;

fn error(e: anyhow::Error) -> PyErr {
    let msg = format!("{e:#}");
    if let Some(io) = e.downcast_ref::<std::io::Error>() {
        return match io.kind() {
            std::io::ErrorKind::NotFound => PyFileNotFoundError::new_err(msg),
            std::io::ErrorKind::AlreadyExists => PyFileExistsError::new_err(msg),
            _ => PyOSError::new_err(msg),
        };
    }
    if e.is::<ureq::Error>() || e.is::<png::EncodingError>() || e.is::<tiff::TiffError>() {
        PyRuntimeError::new_err(msg)
    } else {
        PyValueError::new_err(msg)
    }
}

#[pyfunction]
fn cli(py: Python<'_>, args: Vec<String>) -> u8 {
    py.detach(move || crate::cli(args))
}

#[pyfunction]
fn state(date: Option<&str>, location: Option<[f64; 2]>) -> PyResult<String> {
    calculate_state(date, location)
        .and_then(|s| Ok(serde_json::to_string(&s)?))
        .map_err(error)
}

#[pyfunction]
fn write_state(path: PathBuf, json: &str) -> PyResult<()> {
    cache::expand(&path)
        .and_then(|p| cache::atomic_write(&p, json.as_bytes()))
        .map_err(error)
}

#[pyfunction]
fn write_config(path: PathBuf) -> PyResult<PathBuf> {
    output::write_template(&path).map_err(|e| {
        if let Some(persist) = e.downcast_ref::<tempfile::PersistError>() {
            if persist.error.kind() == std::io::ErrorKind::AlreadyExists {
                return PyFileExistsError::new_err(path);
            }
        }
        error(e)
    })
}

#[pyfunction]
fn settings(path: Option<PathBuf>, patch: &str) -> PyResult<String> {
    let load = || -> Result<String> {
        let path = path.as_deref().map(cache::expand).transpose()?;
        let table = Design::settings(path.as_deref(), Some(serde_json::from_str(patch)?))?;
        let design: Design = table.clone().try_into()?;
        design.validate()?;
        Ok(serde_json::to_string(&table)?)
    };
    load().map_err(error)
}

#[pyfunction]
fn disk<'py>(
    py: Python<'py>,
    json: &str,
    options: &str,
    directory: Option<PathBuf>,
    files: Option<(Option<PathBuf>, Option<PathBuf>)>,
    quiet: bool,
) -> PyResult<(Bound<'py, PyBytes>, String)> {
    let (bytes, metadata) = py
        .detach(move || -> Result<_> {
            let state: State = serde_json::from_str(json)?;
            state.validate()?;
            let opts: Disk = serde_json::from_str(options)?;
            if let Some((output, sidecar)) = files {
                let out = opts.output(&state, output.as_deref(), sidecar.as_deref())?;
                opts.save(&out, &state, Some(json), directory.as_deref(), quiet)?;
                let elevation = if opts.elevation_size == "auto" {
                    crate::MANIFEST.colors[&opts.map_size]
                        .elevation
                        .as_deref()
                        .unwrap_or("auto")
                } else {
                    &opts.elevation_size
                };
                let meta = serde_json::json!([out.image, out.state, elevation]);
                Ok((Vec::new(), meta.to_string()))
            } else {
                let maps = opts.maps(directory.as_deref(), quiet)?;
                Ok((
                    maps.render_rgba(&state, opts.width as usize, opts.transparent_background)?,
                    String::new(),
                ))
            }
        })
        .map_err(error)?;
    Ok((PyBytes::new(py, &bytes), metadata))
}

#[pyfunction]
fn wallpaper<'py>(
    py: Python<'py>,
    config: &str,
    saved: Option<&str>,
    directory: Option<PathBuf>,
    output: Option<PathBuf>,
    sidecar: Option<PathBuf>,
    quiet: bool,
) -> PyResult<(Bound<'py, PyBytes>, String)> {
    let (pixels, metadata) = py
        .detach(move || -> Result<_> {
            let cfg: Design = serde_json::from_str(config)?;
            let c = &cfg.scene;
            let state = if let Some(json) = saved {
                ensure!(
                    c.date.is_empty() && c.location.is_empty(),
                    "pass a state or date/location, not both"
                );
                serde_json::from_str(json)?
            } else {
                cfg.state()?
            };
            let name = state.sky_info(false)?.name;
            let files = output
                .as_deref()
                .map(|p| Output::new(p, sidecar.as_deref()))
                .transpose()?;
            let maps = cfg.maps(directory.as_deref(), quiet)?;
            let pixels = scene::render(&cfg, &state, &maps)?;
            let json = match saved {
                Some(original) => original.to_owned(),
                None => serde_json::to_string_pretty(&state)? + "\n",
            };
            if let Some(out) = &files {
                out.scene(c.width, c.height, &pixels, &json)?;
                if !quiet {
                    out.report();
                }
            }
            let paths = files.map(|out| (out.image, out.state));
            Ok((pixels, serde_json::to_string(&(json, name, paths))?))
        })
        .map_err(error)?;
    Ok((PyBytes::new(py, &pixels), metadata))
}

#[pyfunction]
fn setup_assets(
    py: Python<'_>,
    directory: Option<PathBuf>,
    color: &str,
    elevation: &str,
    force: bool,
    quiet: bool,
) -> PyResult<PathBuf> {
    py.detach(move || -> Result<_> {
        let dir = cache::directory(directory.as_deref())?;
        cache::setup(&dir, cache::profile(color, elevation)?, force, quiet)?;
        Ok(std::path::absolute(dir)?)
    })
    .map_err(error)
}

#[pyfunction]
fn cache_info(directory: Option<PathBuf>) -> PyResult<String> {
    cache::directory(directory.as_deref())
        .and_then(|dir| cache::info(&dir))
        .map(|info| info.to_string())
        .map_err(error)
}

#[pyfunction]
fn clear_assets(directory: Option<PathBuf>, color: &str, elevation: &str) -> PyResult<u64> {
    cache::directory(directory.as_deref())
        .and_then(|dir| cache::clear(&dir, color, elevation))
        .map_err(error)
}

#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    m.add_function(wrap_pyfunction!(cli, m)?)?;
    m.add_function(wrap_pyfunction!(state, m)?)?;
    m.add_function(wrap_pyfunction!(write_state, m)?)?;
    m.add_function(wrap_pyfunction!(settings, m)?)?;
    m.add_function(wrap_pyfunction!(write_config, m)?)?;
    m.add_function(wrap_pyfunction!(disk, m)?)?;
    m.add_function(wrap_pyfunction!(wallpaper, m)?)?;
    m.add_function(wrap_pyfunction!(setup_assets, m)?)?;
    m.add_function(wrap_pyfunction!(cache_info, m)?)?;
    m.add_function(wrap_pyfunction!(clear_assets, m)?)?;
    Ok(())
}

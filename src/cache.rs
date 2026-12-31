//! Writable map cache and configuration shared with the Python CLI.
use crate::{Asset, Maps, MANIFEST};
use anyhow::{ensure, Context, Result};
use sha2::{Digest, Sha256};
use std::env;
use std::fs;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::time::Duration;
use tempfile::NamedTempFile;

pub fn expand(path: &Path) -> Result<PathBuf> {
    if let Ok(rest) = path.strip_prefix("~") {
        return Ok(dirs::home_dir()
            .context("missing home directory")?
            .join(rest));
    }
    Ok(path.to_owned())
}

pub fn stage(target: &Path) -> Result<NamedTempFile> {
    let parent = target
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    fs::create_dir_all(parent)?;
    Ok(NamedTempFile::new_in(parent)?)
}

pub fn atomic_write(path: &Path, bytes: &[u8]) -> Result<()> {
    let mut file = stage(path)?;
    file.write_all(bytes)?;
    file.persist(path)?;
    Ok(())
}

#[derive(Default)]
pub struct Settings {
    pub assets_dir: Option<PathBuf>,
}

impl Settings {
    fn path() -> Result<PathBuf> {
        Ok(dirs::config_local_dir()
            .context("missing config directory")?
            .join("moon-phase-render/config.ini"))
    }

    pub fn read() -> Result<Self> {
        let path = Self::path()?;
        let mut settings = Self::default();
        if path.try_exists()? {
            let mut active = false;
            for line in fs::read_to_string(&path)?.lines().map(str::trim) {
                if line.is_empty() || line.starts_with(['#', ';']) {
                    continue;
                }
                if line.starts_with('[') && line.ends_with(']') {
                    active = line == "[moon-phase-render]";
                } else {
                    let (key, value) = line
                        .split_once('=')
                        .context("invalid configuration; use config --reset")?;
                    if active && key.trim().eq_ignore_ascii_case("assets_dir") {
                        settings.assets_dir = Some(value.trim().into());
                    }
                }
            }
        }
        Ok(settings)
    }

    pub fn configure(dir: Option<PathBuf>, reset: bool) -> Result<()> {
        let path = Self::path()?;
        if reset && path.try_exists()? {
            fs::remove_file(&path)?;
        }
        if let Some(dir) = dir {
            let dir = std::path::absolute(expand(&dir)?)?;
            let value = dir.to_str().context("expected UTF-8 cache path")?;
            ensure!(
                !value.contains(['\n', '\r', '\0']),
                "invalid configuration value"
            );
            atomic_write(
                &path,
                format!("[moon-phase-render]\nassets_dir = {value}\n").as_bytes(),
            )?;
        }
        println!(
            "Configuration: {}\nMaps: {}",
            path.display(),
            directory(None)?.display()
        );
        Ok(())
    }
}

pub fn configured(path: Option<&Path>) -> Result<Option<PathBuf>> {
    if let Some(path) = path {
        return Ok(Some(expand(path)?));
    }
    if let Some(path) = env::var_os("MOON_PHASE_RENDER_ASSETS_DIR").filter(|p| !p.is_empty()) {
        return Ok(Some(expand(Path::new(&path))?));
    }
    Settings::read()?
        .assets_dir
        .as_deref()
        .map(expand)
        .transpose()
}

pub fn directory(path: Option<&Path>) -> Result<PathBuf> {
    if let Some(dir) = configured(path)? {
        return Ok(dir);
    }
    Ok(dirs::cache_dir()
        .context("missing user cache directory")?
        .join("moon-phase-render/maps"))
}

pub fn profile(color: &str, elevation: &str) -> Result<[&'static Asset; 2]> {
    let rgb = MANIFEST
        .colors
        .get(color)
        .context("map-size must be 2k, 4k, 8k, 16k or full")?;
    let key = if elevation == "auto" {
        rgb.elevation
            .as_deref()
            .context("missing default elevation")?
    } else {
        elevation
    };
    Ok([
        rgb,
        MANIFEST
            .elevations
            .get(key)
            .context("elevation-size must be auto, 4, 16 or 64")?,
    ])
}

/// Resolve one selected map pair. Explicit directories always override bundled data.
pub fn load(
    color: &str,
    elevation: &str,
    path: Option<&Path>,
    offline: bool,
    quiet: bool,
) -> Result<Maps> {
    let [rgb, dem] = profile(color, elevation)?;
    let configured = configured(path)?;
    if configured.is_none() && color == "2k" && matches!(elevation, "auto" | "4") {
        return Maps::bundled();
    }
    let dir = directory(configured.as_deref())?;
    if offline {
        for asset in [rgb, dem] {
            ensure!(dir.join(&asset.name).is_file(),
                "missing offline map: {}. Run without --offline to cache it, or use --map-size 2k without a custom cache for bundled maps",
                dir.join(&asset.name).display());
        }
    } else {
        setup(&dir, [rgb, dem], false, quiet)?;
    }
    Maps::open(&dir.join(&rgb.name), &dir.join(&dem.name))
}

fn writable(dir: &Path) -> Result<()> {
    if dir.exists() {
        let dir = dir.canonicalize()?;
        // Never replace/remove package resources, even via a directory symlink.
        let checkout = Path::new(env!("CARGO_MANIFEST_DIR")).join("src/data");
        let packaged = dir.join("maps.json").is_file() && dir.join("README.md").is_file();
        ensure!(
            !packaged && checkout.canonicalize().ok().as_ref() != Some(&dir),
            "cannot modify bundled maps"
        );
    }
    Ok(())
}

fn install(dir: &Path, asset: &Asset, mut source: impl Read) -> Result<()> {
    let mut tmp = tempfile::Builder::new()
        .prefix(&format!(".{}-", asset.name))
        .suffix(".part")
        .tempfile_in(dir)?;
    let mut hash = Sha256::new();
    let mut count = 0u64;
    let mut buf = vec![0; 1024 * 1024];
    loop {
        let n = source.read(&mut buf)?;
        if n == 0 {
            break;
        }
        count += n as u64;
        ensure!(count <= asset.size, "unexpected size for {}", asset.name);
        hash.update(&buf[..n]);
        tmp.write_all(&buf[..n])?;
    }
    ensure!(
        count == asset.size && format!("{:x}", hash.finalize()) == asset.sha256,
        "integrity check failed for {}",
        asset.name
    );
    tmp.persist(dir.join(&asset.name))?;
    Ok(())
}

pub fn setup(dir: &Path, assets: [&Asset; 2], force: bool, quiet: bool) -> Result<()> {
    writable(dir)?;
    fs::create_dir_all(dir)?;
    let mut pending = Vec::new();
    for a in assets {
        if force || !a.verified(&dir.join(&a.name))? {
            pending.push(a);
        }
    }
    if pending.is_empty() {
        return Ok(());
    }
    let bytes = pending.iter().map(|a| a.size).sum::<u64>() + 16 * 1024 * 1024;
    ensure!(
        fs2::available_space(dir)? >= bytes,
        "insufficient free space in {}",
        dir.display()
    );
    let agent = ureq::Agent::config_builder()
        .https_only(true)
        .user_agent("moon-phase-render/0.6.0")
        .timeout_connect(Some(Duration::from_secs(60)))
        // Large NASA TIFFs can take over a minute to return their first byte.
        .timeout_per_read(Some(Duration::from_secs(180)))
        .build()
        .new_agent();
    for a in pending {
        if !quiet {
            eprintln!(
                "Downloading {} ({:.1} MiB)",
                a.name,
                a.size as f64 / 1048576.
            );
        }
        let mut response = agent
            .get(format!("{}/{}", MANIFEST.base, a.name))
            .header("Accept-Encoding", "identity")
            .call()?;
        if let Some(header) = response.headers().get("Content-Length") {
            ensure!(
                header.to_str()?.parse::<u64>()? == a.size,
                "unexpected source size for {}",
                a.name
            );
        }
        install(dir, a, response.body_mut().as_reader())?;
    }
    Ok(())
}

fn all() -> impl Iterator<Item = &'static Asset> {
    MANIFEST.colors.values().chain(MANIFEST.elevations.values())
}

fn partials(dir: &Path, assets: &[&Asset]) -> Result<Vec<PathBuf>> {
    let mut paths = Vec::new();
    if dir.try_exists()? {
        for entry in fs::read_dir(dir)? {
            let entry = entry?;
            let name = entry.file_name();
            let name = name.to_string_lossy();
            if name.ends_with(".part")
                && assets
                    .iter()
                    .any(|a| name.starts_with(&format!(".{}-", a.name)))
            {
                paths.push(entry.path());
            }
        }
    }
    Ok(paths)
}

pub fn info(dir: &Path) -> Result<serde_json::Value> {
    let size = |path: &Path| path.metadata().map_or(0, |m| m.len());
    let present = |a: &Asset| size(&dir.join(&a.name)) == a.size;
    let cached = all().map(|a| size(&dir.join(&a.name))).sum::<u64>();
    let partial = partials(dir, &all().collect::<Vec<_>>())?
        .iter()
        .filter(|p| !p.is_symlink())
        .map(|p| size(p))
        .sum::<u64>();
    let mut profiles = serde_json::Map::new();
    for name in MANIFEST.colors.keys() {
        let [color, dem] = profile(name, "auto")?;
        profiles.insert(
            name.clone(),
            serde_json::json!({
                "download_bytes": color.size + dem.size, "color_ready": present(color),
                "ready": present(color) && present(dem)
            }),
        );
    }
    let mut elevations = serde_json::Map::new();
    for (name, dem) in &MANIFEST.elevations {
        elevations.insert(
            name.clone(),
            serde_json::json!({"download_bytes": dem.size, "ready": present(dem)}),
        );
    }
    Ok(
        serde_json::json!({"directory": dir, "cached_bytes": cached, "partial_bytes": partial,
        "profiles": profiles, "elevations": elevations}),
    )
}

pub fn clear(dir: &Path, name: &str, elevation: &str) -> Result<u64> {
    writable(dir)?;
    let assets = if name == "all" {
        all().collect()
    } else {
        let [color, dem] = profile(name, elevation)?;
        // Other sets may have selected a non-default elevation override.
        if MANIFEST
            .colors
            .values()
            .any(|a| a.name != color.name && dir.join(&a.name).is_file())
        {
            vec![color]
        } else {
            vec![color, dem]
        }
    };
    let mut removed = 0;
    for path in partials(dir, &assets)?
        .into_iter()
        .chain(assets.iter().map(|a| dir.join(&a.name)))
    {
        if path.is_file() || path.is_symlink() {
            if !path.is_symlink() {
                removed += path.metadata()?.len();
            }
            fs::remove_file(path)?;
        }
    }
    Ok(removed)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn failed_install_and_selective_cleanup() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let root = dir.path();
        let [color, height] = profile("2k", "auto")?;
        let old = root.join(&color.name);
        fs::write(&old, b"old")?;
        assert!(install(root, color, &b"bad"[..]).is_err());
        assert_eq!(fs::read(&old)?, b"old");
        assert_eq!(fs::read_dir(root)?.count(), 1);
        fs::write(root.join(&height.name), b"shared")?;
        fs::write(root.join(&profile("4k", "auto")?[0].name), b"other")?;
        fs::write(root.join("mine.part"), b"unrelated")?;
        clear(root, "2k", "auto")?;
        assert!(!old.exists() && root.join(&height.name).exists());
        clear(root, "all", "auto")?;
        assert_eq!(fs::read_dir(root)?.count(), 1);
        assert!(root.join("mine.part").exists());
        Ok(())
    }
}

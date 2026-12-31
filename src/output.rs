//! Staged, verified PNG and lunar JSON writes shared by both interfaces.
use crate::cache::{self, expand};
use anyhow::{ensure, Context, Result};
use std::fs::{self, File};
use std::io::{BufReader, Write};
use std::path::{Path, PathBuf};

// Compare canonical parent directories even when neither output exists yet.
pub fn destination(path: &Path) -> Result<PathBuf> {
    let path = std::path::absolute(expand(path)?)?;
    let parent = path.parent().context("missing output directory")?;
    fs::create_dir_all(parent)?;
    Ok(parent
        .canonicalize()?
        .join(path.file_name().context("missing filename")?))
}

fn check_png(path: &Path, width: u32, height: u32) -> Result<()> {
    let mut reader = png::Decoder::new(BufReader::new(File::open(path)?)).read_info()?;
    let info = reader.info();
    ensure!(
        info.width == width
            && info.height == height
            && !info.interlaced
            && info.color_type == png::ColorType::Rgba
            && info.bit_depth == png::BitDepth::Eight,
        "unexpected PNG format"
    );
    for _ in 0..height {
        ensure!(reader.next_row()?.is_some(), "incomplete PNG");
    }
    reader.finish()?;
    Ok(())
}

/// Options common to a file export and in-memory Moon rendering.
#[derive(serde::Deserialize)]
pub(crate) struct Disk {
    pub width: u32,
    pub transparent_background: bool,
    pub map_size: String,
    pub elevation_size: String,
    pub temporary_maps: bool,
    pub offline: bool,
}

impl Disk {
    pub fn maps(&self, dir: Option<&Path>, quiet: bool) -> Result<crate::Maps> {
        ensure!(
            (4..=65536).contains(&self.width),
            "width must be between 4 and 65536"
        );
        ensure!(
            !self.temporary_maps || (!self.offline && dir.is_none()),
            "temporary_maps conflicts with offline or assets_dir"
        );
        let tmp = self.temporary_maps.then(tempfile::tempdir).transpose()?;
        cache::load(
            &self.map_size,
            &self.elevation_size,
            tmp.as_ref().map(|t| t.path()).or(dir),
            self.offline,
            quiet,
        )
    }

    pub fn output(
        &self,
        state: &crate::State,
        image: Option<&Path>,
        sidecar: Option<&Path>,
    ) -> Result<Output> {
        let stamp = state.timestamp_utc.replace(['-', ':', '.'], "");
        let default = PathBuf::from(format!("renders/moon-{stamp}-{}.png", self.width));
        Output::new(image.unwrap_or(&default), sidecar)
    }

    pub fn save(
        &self,
        out: &Output,
        state: &crate::State,
        json: Option<&str>,
        dir: Option<&Path>,
        quiet: bool,
    ) -> Result<()> {
        let maps = self.maps(dir, quiet)?;
        out.save(self.width, self.width, json, |file| {
            maps.render_png(
                state,
                self.width as usize,
                self.transparent_background,
                file,
            )
        })?;
        if !quiet {
            out.report();
        }
        Ok(())
    }
}

pub struct Output {
    pub image: PathBuf,
    pub state: PathBuf,
}

impl Output {
    pub fn new(image: &Path, state: Option<&Path>) -> Result<Self> {
        ensure!(
            image
                .extension()
                .is_some_and(|s| s.eq_ignore_ascii_case("png")),
            "output must have a .png extension"
        );
        let image = destination(image)?;
        let state = destination(state.unwrap_or(&image.with_extension("json")))?;
        ensure!(image != state, "PNG and JSON paths must differ");
        Ok(Self { image, state })
    }

    pub fn save(
        &self,
        width: u32,
        height: u32,
        json: Option<&str>,
        encode: impl FnOnce(&mut File) -> Result<()>,
    ) -> Result<()> {
        let mut file = cache::stage(&self.image)?;
        encode(file.as_file_mut())?;
        check_png(file.path(), width, height)?;
        if let Some(json) = json {
            cache::atomic_write(&self.state, json.as_bytes())?;
        }
        file.persist(&self.image)?;
        Ok(())
    }

    pub fn scene(&self, w: u32, h: u32, pixels: &[u8], json: &str) -> Result<()> {
        self.save(w, h, Some(json), |file| {
            let mut encoder = png::Encoder::new(file, w, h);
            encoder.set_color(png::ColorType::Rgba);
            encoder.set_depth(png::BitDepth::Eight);
            let mut writer = encoder.write_header()?;
            writer.write_image_data(pixels)?;
            writer.finish()?;
            Ok(())
        })
    }

    pub fn report(&self) {
        eprintln!(
            "State: {}\nImage: {}",
            self.state.display(),
            self.image.display()
        );
    }
}

pub fn write_template(path: &Path) -> Result<PathBuf> {
    let path = destination(path)?;
    let mut file = cache::stage(&path)?;
    file.write_all(crate::scene::TEMPLATE.as_bytes())?;
    file.persist_noclobber(&path)?;
    Ok(path)
}

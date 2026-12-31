//! Map decoding, asset pins shared with Python, and broad terrain displacement.
use anyhow::{bail, ensure, Context, Result};
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fs::File;
use std::io::{self, BufReader, Read, Seek};
use std::path::Path;
use std::sync::LazyLock;
use tiff::decoder::{Decoder, DecodingResult, Limits};
use tiff::ColorType;
use zune_jpeg::{zune_core::bytestream::ZCursor, JpegDecoder};

#[derive(Deserialize)]
pub struct Asset {
    pub name: String,
    pub size: u64,
    pub sha256: String,
    pub elevation: Option<String>,
}

impl Asset {
    pub fn verified(&self, path: &Path) -> Result<bool> {
        if !path.is_file() || path.metadata()?.len() != self.size {
            return Ok(false);
        }
        let mut hash = Sha256::new();
        io::copy(&mut File::open(path)?, &mut hash)?;
        Ok(format!("{:x}", hash.finalize()) == self.sha256)
    }
}

#[derive(Deserialize)]
pub struct Manifest {
    pub base: String,
    pub colors: BTreeMap<String, Asset>,
    pub elevations: BTreeMap<String, Asset>,
}

pub static MANIFEST: LazyLock<Manifest> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../data/maps.json")).expect("invalid map manifest")
});

pub(crate) struct Map<T> {
    pub width: usize,
    pub data: Vec<T>,
}

impl<T: Copy + Into<f32>> Map<T> {
    /// Bilinear interpolation at texel centers. Longitude wraps, latitude clamps.
    #[inline]
    pub fn sample<const CHANNELS: usize>(&self, [u, v]: [f32; 2]) -> [f32; CHANNELS] {
        let w = self.width;
        let h = w / 2;
        let x = u * w as f32 - 0.5;
        let y = (v * h as f32 - 0.5).clamp(0., (h - 1) as f32);
        let a = x - x.floor();
        let b = y - y.floor();
        let left = (x.floor() as i32).rem_euclid(w as i32) as usize;
        let right = if left + 1 == w { 0 } else { left + 1 };
        let j = y as usize;
        std::array::from_fn(|c| {
            let row = |r: usize| {
                let base = r * w * CHANNELS + c;
                (1. - a) * self.data[base + left * CHANNELS].into()
                    + a * self.data[base + right * CHANNELS].into()
            };
            (1. - b) * row(j) + b * row((j + 1).min(h - 1))
        })
    }
}

impl Map<f32> {
    pub fn height(&self, uv: [f32; 2]) -> f32 {
        self.sample::<1>(uv)[0]
    }

    // Pillow's BOX includes source pixel centers inside each output footprint.
    // Use two passes with f64 accumulators, rounding each result back to f32.
    fn relief(&self) -> Self {
        const W: usize = 256;
        let scale = self.width as f64 / W as f64;
        let bounds = |i: usize, n: usize| {
            let start = (i as f64 * scale).round() as usize;
            let end = ((i + 1) as f64 * scale).round() as usize;
            if start == end {
                let center = (((i as f64 + 0.5) * scale) as usize).min(n - 1);
                center..center + 1
            } else {
                start..end
            }
        };
        let mut rows = Vec::with_capacity(W * self.width / 2);
        for row in self.data.chunks_exact(self.width) {
            for i in 0..W {
                let pixels = &row[bounds(i, self.width)];
                rows.push(
                    (pixels.iter().map(|&x| x as f64).sum::<f64>() / pixels.len() as f64) as f32,
                );
            }
        }
        let mut data = Vec::with_capacity(W * W / 2);
        for j in 0..W / 2 {
            let range = bounds(j, self.width / 2);
            for i in 0..W {
                let sum = range.clone().map(|r| rows[r * W + i] as f64).sum::<f64>();
                data.push((sum / range.len() as f64) as f32);
            }
        }
        Self { width: W, data }
    }
}

fn jpeg(bytes: &[u8]) -> Result<Map<u8>> {
    let mut decoder = JpegDecoder::new(ZCursor::new(bytes));
    decoder.decode_headers()?;
    let info = decoder.info().context("missing JPEG header")?;
    let width = info.width as usize;
    ensure!(
        width == 2 * info.height as usize && width > 0 && width <= 8192 && info.components == 3,
        "expected a 2:1 RGB JPEG"
    );
    let data = decoder.decode()?;
    ensure!(data.len() == width * width / 2 * 3, "invalid JPEG data");
    Ok(Map { width, data })
}

fn tiff<R: Read + Seek>(
    source: R,
    path: Option<&Path>,
    color: bool,
) -> Result<(usize, DecodingResult)> {
    let mut decoder = Decoder::new(source)?;
    let (w, h) = decoder.dimensions()?;
    let width = w as usize;
    ensure!(
        width > 0 && width <= 27360 && width == 2 * h as usize,
        "expected a 2:1 global map"
    );
    match (color, decoder.colortype()?) {
        (true, ColorType::RGB(8 | 16)) | (false, ColorType::Gray(32)) => (),
        _ => bail!("expected an RGB color or float32 elevation map"),
    }
    // Only the pinned NASA editions may exceed the ordinary pixel budget.
    if width * width / 2 > 89_478_485 {
        let path = path.context("oversize map")?;
        let asset = MANIFEST
            .colors
            .values()
            .chain(MANIFEST.elevations.values())
            .find(|a| path.file_name().is_some_and(|n| n == a.name.as_str()))
            .context("unknown oversize map")?;
        ensure!(asset.verified(path)?, "unverified oversize map");
    }
    let mut limits = Limits::default();
    limits.decoding_buffer_size = width * width / 2 * if color { 6 } else { 4 };
    Ok((width, decoder.with_limits(limits).read_image()?))
}

fn color_map(path: &Path) -> Result<Map<u8>> {
    if path
        .extension()
        .is_some_and(|ext| ext.eq_ignore_ascii_case("jpg"))
    {
        ensure!(path.metadata()?.len() <= 128 * 1024 * 1024, "oversize JPEG");
        return jpeg(&std::fs::read(path)?);
    }
    let (width, image) = tiff(BufReader::new(File::open(path)?), Some(path), true)?;
    let data = match image {
        DecodingResult::U8(data) => data,
        DecodingResult::U16(data) => data.into_iter().map(|c| (c >> 8) as u8).collect(),
        _ => bail!("expected unsigned RGB pixels"),
    };
    ensure!(data.len() == width * width / 2 * 3, "invalid color data");
    Ok(Map { width, data })
}

fn terrain<R: Read + Seek>(source: R, path: Option<&Path>) -> Result<(Map<f32>, Map<f32>)> {
    let (width, image) = tiff(source, path, false)?;
    let DecodingResult::F32(data) = image else {
        bail!("expected float32 elevation in kilometres")
    };
    ensure!(
        data.len() == width * width / 2 && data.iter().all(|v| v.abs() < 15.),
        "invalid lunar elevation range"
    );
    let dem = Map { width, data };
    let relief = dem.relief();
    Ok((dem, relief))
}

/// Decoded maps can be reused across multiple instants.
pub struct Maps {
    pub(crate) color: Map<u8>,
    pub(crate) dem: Map<f32>,
    pub(crate) relief: Map<f32>,
}

impl Maps {
    pub fn open(color: &Path, elevation: &Path) -> Result<Self> {
        let (rgb, heights) = rayon::join(
            || color_map(color).with_context(|| color.display().to_string()),
            || {
                terrain(BufReader::new(File::open(elevation)?), Some(elevation))
                    .with_context(|| elevation.display().to_string())
            },
        );
        let (dem, relief) = heights?;
        Ok(Self {
            color: rgb?,
            dem,
            relief,
        })
    }

    pub fn bundled() -> Result<Self> {
        let (rgb, heights) = rayon::join(
            || jpeg(include_bytes!("../data/lroc_color_2k.jpg")),
            || terrain(io::Cursor::new(include_bytes!("../data/ldem_4.tif")), None),
        );
        let (dem, relief) = heights?;
        Ok(Self {
            color: rgb?,
            dem,
            relief,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn seam_and_poles() {
        let map = Map {
            width: 4,
            data: vec![0., 1., 2., 3., 4., 5., 6., 7.],
        };
        assert_eq!(map.height([0., -1.]), 1.5);
        assert_eq!(map.height([1., 0.]), 1.5);
        assert_eq!(map.height([-0.125, 1.]), 7.);
        assert_eq!(map.height([0.125, 0.5]), 2.);
    }
}

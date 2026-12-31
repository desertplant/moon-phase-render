//! Orthographic rendering in parallel strips. All distances are in kilometres.
use crate::{Maps, State};
use anyhow::{ensure, Context, Result};
use rayon::prelude::*;
use std::f32::consts::{PI, TAU};
use std::io::Write;

const RADIUS: f32 = 1737.4;
const SCALE: f32 = 2.1;
type Vec3 = [f32; 3];
type Pixel = [u8; 4];

struct Scene<'a> {
    maps: &'a Maps,
    width: usize,
    step: f32,
    energy: f32,
    up: Vec3,
    right: Vec3,
    eye: Vec3,
    sun: Vec3,
}

fn uv([x, y, z]: Vec3) -> [f32; 2] {
    [0.5 + y.atan2(x) / TAU, 0.5 - z.clamp(-1., 1.).asin() / PI]
}

fn byte(value: f32) -> u8 {
    (value.clamp(0., 1.) * 255.).round_ties_even() as u8
}

impl<'a> Scene<'a> {
    fn new(maps: &'a Maps, state: &State, width: usize) -> Result<Self> {
        ensure!(
            (4..=65536).contains(&width),
            "width must be between 4 and 65536"
        );
        state.validate()?;
        let eye = state.view().map(|x| x as f32);
        let up = state.camera_up.map(|x| x as f32);
        let [a, b, c] = up;
        let [x, y, z] = eye;
        let right = [b * z - c * y, c * x - a * z, a * y - b * x];
        let blend = ((state.illumination_fraction - 0.2) / 0.8).clamp(0., 1.);
        let energy = (10. - 6.5 * blend * blend * (3. - 2. * blend)) as f32 / PI;
        let step = (1. / maps.dem.width as f32).max(1.35 * SCALE / (TAU * width as f32));
        Ok(Self {
            maps,
            width,
            step,
            energy,
            up,
            right,
            eye,
            sun: state.sun_direction.map(|v| v as f32),
        })
    }

    fn light(&self, n: Vec3, [u, v]: [f32; 2]) -> f32 {
        let [x, y, z] = n;
        let [sx, sy, sz] = self.sun;
        let mu = x * sx + y * sy + z * sz;
        if mu < -0.1 {
            return 0.;
        }
        // Terrain slope in local east/north directions. Don't differentiate
        // details finer than a map texel or the projected image pixel.
        let c = (x * x + y * y).sqrt().max(1e-5);
        let step = self.step;
        let km = TAU * RADIUS * step;
        let du = step / (2. * c);
        let dem = &self.maps.dem;
        let east = (dem.height([u + du, v]) - dem.height([u - du, v])) / km;
        let north = (dem.height([u, v - step]) - dem.height([u, v + step])) / km;
        let mut incidence = (mu - east * ((x * sy - y * sx) / c) - north * ((sz - z * mu) / c))
            / (1. + east * east + north * north).sqrt();
        // Broad relief can occlude grazing sunlight near the terminator.
        if mu.abs() < 0.1 && incidence > 0. {
            let relief = &self.maps.relief;
            let base = relief.height([u, v]);
            let mut horizon = -0.1_f32;
            for d in [15., 30., 50., 80., 120., 180.] {
                let p: Vec3 = std::array::from_fn(|i| n[i] + self.sun[i] * (d / RADIUS));
                let norm = (p[0] * p[0] + p[1] * p[1] + p[2] * p[2]).sqrt();
                let rise = relief.height(uv(p.map(|a| a / norm))) - base;
                horizon = horizon.max(rise / d - d / (2. * RADIUS));
            }
            incidence *= ((mu - horizon) / 0.012 + 0.5).clamp(0., 1.);
        }
        incidence.clamp(0., 1.)
    }

    fn pixel(&self, x: f32, y: f32) -> Pixel {
        let surface = |radius: f32| {
            let z = (radius * radius - x * x - y * y).max(0.).sqrt();
            std::array::from_fn(|i| (self.right[i] * x + self.up[i] * y + self.eye[i] * z) / radius)
        };
        let r2 = x * x + y * y;
        let scale = self.width as f32 / SCALE;
        if r2 >= (1.007 + 1. / scale).powi(2) {
            return [0; 4];
        }
        let radius = 1. + self.maps.relief.height(uv(surface(1.))) / RADIUS;
        let alpha = byte((radius - r2.sqrt()) * scale + 0.5);
        if alpha == 0 {
            return [0; 4];
        }
        let n = surface(radius);
        let coords = uv(n);
        let power = self.light(n, coords) * self.energy + 0.05 * 0.38;
        // Combine sRGB decoding and re-encoding into one shared exponent
        // except in the linear toe of the output transfer function.
        let gain = power.powf(1. / 2.4);
        let [r, g, b] = self.maps.color.sample::<3>(coords).map(|channel| {
            let encoded = channel / 255. + 0.055;
            let lit = encoded * gain - 0.055;
            let color = if lit < 0.04045 {
                12.92 * (encoded / 1.055).powf(2.4) * power
            } else {
                lit
            };
            ((byte(color) as u16 * alpha as u16 + 127) / 255) as u8
        });
        [r, g, b, alpha]
    }

    fn draw(&self, mut output: impl Write, transparent: bool) -> Result<()> {
        let w = self.width;
        let axis = |i: usize| (i as f32 + 0.5 - w as f32 / 2.) * (SCALE / w as f32);
        // Three neighboring rows on either side make strip boundaries invisible.
        // At most ~32 MiB of scratch for both strips, independent of image size.
        let rows = (4_194_304 / w).min(256);
        let mut pixels = vec![[0; 4]; w * (rows + 6).min(w)];
        let mut scratch = pixels.clone();
        for start in (0..w).step_by(rows) {
            let end = (start + rows).min(w);
            let first = start.saturating_sub(3);
            let count = ((end + 3).min(w) - first) * w;
            let mut src = &mut pixels[..count];
            let mut dst = &mut scratch[..count];
            src.par_chunks_mut(w).enumerate().for_each(|(j, row)| {
                let y = -axis(first + j);
                for (i, p) in row.iter_mut().enumerate() {
                    *p = self.pixel(axis(i), y);
                }
                for _ in 0..3 {
                    let mut left = row[0];
                    for i in 0..w {
                        let current = row[i];
                        row[i] = blur(left, current, row[(i + 1).min(w - 1)]);
                        left = current;
                    }
                }
            });
            for _ in 0..3 {
                dst.par_chunks_mut(w).enumerate().for_each(|(j, row)| {
                    let base = j * w;
                    let top = base.saturating_sub(w);
                    let bottom = (base + w).min(count - w);
                    for (i, p) in row.iter_mut().enumerate() {
                        *p = blur(src[top + i], src[base + i], src[bottom + i]);
                    }
                });
                std::mem::swap(&mut src, &mut dst);
            }
            let strip = &mut src[(start - first) * w..(end - first) * w];
            for pixel in strip.iter_mut() {
                let a = pixel[3] as u16;
                if a != 0 && a != 255 {
                    for channel in &mut pixel[..3] {
                        *channel = ((*channel as u16 * 255 / a).min(255)) as u8;
                    }
                }
                if !transparent {
                    for channel in &mut pixel[..3] {
                        *channel = ((*channel as u16 * a + 127) / 255) as u8;
                    }
                    pixel[3] = 255;
                }
            }
            output.write_all(strip.as_flattened())?;
        }
        Ok(())
    }
}

// Pillow GaussianBlur(0.48): three extended box passes per axis. Each pass
// assigns 0.48² / (2 * 3) = 0.0384 to each neighbor and rounds to 8 bits.
#[inline]
fn blur(left: Pixel, center: Pixel, right: Pixel) -> Pixel {
    std::array::from_fn(|i| {
        let c = center[i] as i32;
        (c + ((644245 * (left[i] as i32 + right[i] as i32 - 2 * c) + (1 << 23)) >> 24)) as u8
    })
}

impl Maps {
    pub fn render_rgba(&self, state: &State, width: usize, transparent: bool) -> Result<Vec<u8>> {
        let scene = Scene::new(self, state, width)?;
        let mut rgba = Vec::new();
        rgba.try_reserve_exact(width.checked_mul(width * 4).context("image too large")?)?;
        scene.draw(&mut rgba, transparent)?;
        Ok(rgba)
    }

    /// Stream directly to a PNG without allocating a width² output buffer.
    pub fn render_png(
        &self,
        state: &State,
        width: usize,
        transparent: bool,
        output: impl Write,
    ) -> Result<()> {
        let scene = Scene::new(self, state, width)?;
        let mut encoder = png::Encoder::new(output, width as u32, width as u32);
        encoder.set_color(png::ColorType::Rgba);
        encoder.set_depth(png::BitDepth::Eight);
        encoder.set_compression(png::Compression::Fast);
        let mut writer = encoder.write_header()?;
        let mut stream = writer.stream_writer_with_size(64 * 1024)?;
        scene.draw(&mut stream, transparent)?;
        stream.finish()?;
        writer.finish()?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;
    #[test]
    fn strip_png_matches_memory() -> Result<()> {
        let maps = Maps::bundled()?;
        let state = crate::calculate_state(Some("2026-12-17"), None)?;
        let w = 513;
        let rgba = maps.render_rgba(&state, w, true)?;
        assert_eq!(rgba[3], 0);
        assert_eq!(rgba[(w * w / 2) * 4 + 3], 255);
        let mut png = Vec::new();
        maps.render_png(&state, w, true, &mut png)?;
        let mut reader = png::Decoder::new(Cursor::new(png)).read_info()?;
        let mut decoded = vec![0; rgba.len()];
        reader.next_frame(&mut decoded)?;
        assert_eq!(rgba, decoded);
        Ok(())
    }
}

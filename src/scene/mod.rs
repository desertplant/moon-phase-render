//! Native scene composition shared by the standalone CLI and Python.
mod config;
mod labels;
mod paint;
use crate::{Maps, State};
use anyhow::{Context, Result};
use config::Rgb;
pub use config::{Design, TEMPLATE};
use flate2::read::GzDecoder;
use paint::{Painter, Point};
use std::collections::BTreeMap;
use std::sync::LazyLock;

pub const SKY_LICENSE: &str = include_str!("../data/sky.LICENSE");
pub const FONT_LICENSE: &str = include_str!("../data/font.LICENSE");
type Figures = BTreeMap<String, Vec<Vec<Point>>>;
type Label = (String, String, f64, f64);
type Catalog = (Vec<[f64; 4]>, Figures, Vec<Label>);
static CATALOG: LazyLock<Catalog> = LazyLock::new(|| {
    let bytes = include_bytes!("../data/sky.json.gz");
    serde_json::from_reader(GzDecoder::new(&bytes[..])).expect("invalid bundled sky catalog")
});

struct Chart<'a> {
    cfg: &'a Design,
    basis: [[f64; 3]; 3],
    center: Point,
    radius: f64,
    scale: f64,
    active: &'a str,
}

fn dot(a: [f64; 3], b: [f64; 3]) -> f64 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}

impl Chart<'_> {
    fn project(&self, [ra, dec]: Point) -> Option<Point> {
        let (s, c) = ra.to_radians().sin_cos();
        let (v, u) = dec.to_radians().sin_cos();
        let [x, y, z] = self.basis.map(|axis| dot(axis, [u * c, u * s, v]));
        if z <= -0.5 {
            return None;
        }
        let k = self.scale / (1. + z);
        Some([self.center[0] + k * x, self.center[1] - k * y])
    }

    fn visible(&self, [x, y]: Point) -> bool {
        x >= 0. && y >= 0. && x < self.cfg.scene.width as f64 && y < self.cfg.scene.height as f64
    }

    fn draw_chart(&self, out: &mut Painter) {
        let cfg = self.cfg;
        let h = cfg.scene.height as f64;
        let f = &cfg.constellations;
        if cfg.sky.style != "stars" && f.line_width > 0. {
            let labeled = cfg.sky.style == "labeled";
            for (symbol, segments) in &CATALOG.1 {
                let active = symbol == self.active;
                let color = if active {
                    f.highlight_color
                } else if labeled {
                    f.labeled_color
                } else {
                    f.line_color
                };
                let width = ((h / if labeled { 1080. } else { 1500. }).max(0.5)
                    + if active { 1. } else { 0. })
                    * f.line_width;
                for line in segments.iter().flat_map(|p| p.windows(2)) {
                    if let (Some(a), Some(b)) = (self.project(line[0]), self.project(line[1])) {
                        out.line(a, b, width, color);
                    }
                }
            }
        }
        let stars = &cfg.stars;
        for &[ra, dec, mag, bv] in &CATALOG.0 {
            if mag > stars.magnitude_limit {
                continue;
            }
            let Some([x, y]) = self.project([ra, dec]).filter(|p| self.visible(*p)) else {
                continue;
            };
            let t = ((bv + 0.2) / 1.8).clamp(0., 1.);
            let color = stars
                .color
                .map(|v| v.0.map(|a| a as f64 / 255.))
                .unwrap_or([0.72 + 0.52 * t, 0.88, 1.1 - 0.56 * t]);
            let power = 10f64.powf(-0.19 * (mag - 3.));
            let sigma = stars.size * ((0.5 + 0.45 * power.sqrt()) * h / 1080.).max(0.48);
            let r = (8. * sigma).ceil() as i32;
            for j in y as i32 - r..=y as i32 + r {
                for i in x as i32 - r..=x as i32 + r {
                    let Some(pixel) = out.pixel(i, j) else {
                        continue;
                    };
                    let d = ((i as f64 + 0.5 - x).powi(2) + (j as f64 + 0.5 - y).powi(2))
                        / (2. * sigma * sigma);
                    let light = 185.
                        * stars.brightness
                        * power
                        * ((-d).exp() + stars.glow * (-d / 9.).exp());
                    for (ch, c) in pixel.iter_mut().zip(color) {
                        *ch = (*ch as f64 + light * c) as u8;
                    }
                }
            }
        }
    }

    // Fixed seed per frame; independent of the Moon's position and time.
    fn random(&self, out: &mut Painter, base: Rgb) {
        let s = &self.cfg.stars;
        let mut seed = s.seed as u64;
        let mut sample = || {
            seed = seed
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            (seed >> 11) as f64 / (1u64 << 53) as f64
        };
        let w = self.cfg.scene.width as i32;
        let h = self.cfg.scene.height as i32;
        let color = s.color.unwrap_or(Rgb([255; 3]));
        let r = (s.blur * 3.).ceil() as i32;
        let kernel: Vec<_> = (-r..=r)
            .map(|d| {
                if r == 0 {
                    1.
                } else {
                    (-(d * d) as f64 / (2. * s.blur.powi(2))).exp()
                }
            })
            .collect();
        let norm = kernel.iter().sum::<f64>().powi(2);
        for _ in 0..((w * h) as f64 * s.density) as usize {
            let x = (sample() * w as f64) as i32;
            let y = (sample() * h as f64) as i32;
            let brightness = (s.brightness * sample().powi(2)).min(1.) / norm;
            for (j, a) in kernel.iter().enumerate() {
                for (i, b) in kernel.iter().enumerate() {
                    let Some(p) = out.pixel(x + i as i32 - r, y + j as i32 - r) else {
                        continue;
                    };
                    for (k, channel) in p.iter_mut().enumerate() {
                        *channel = (*channel as f64
                            + (color.0[k] as f64 - base.0[k] as f64) * brightness * a * b)
                            as u8;
                    }
                }
            }
        }
    }
}

/// Render a complete, opaque RGBA canvas. The Moon itself remains a separately
/// reusable, transparent disk in the core module.
pub fn render(cfg: &Design, state: &State, maps: &Maps) -> Result<Vec<u8>> {
    cfg.validate()?;
    let info = state.sky_info(cfg.caption.mode == "details")?;
    let (w, h) = (cfg.scene.width, cfg.scene.height);
    let moon = &cfg.moon;
    let side = (w.min(h) as f64 * moon.diameter * 2.1 / 2.)
        .round_ties_even()
        .max(4.) as usize;
    let center = [w as f64 * moon.x, h as f64 * moon.y];
    let chart = Chart {
        cfg,
        basis: state.sky_basis.context("missing camera")?,
        center,
        radius: side as f64 / 2.1,
        scale: h as f64 / (2. * (cfg.sky.field_of_view.to_radians() / 4.).tan()),
        active: if cfg.constellations.highlight {
            &info.symbol
        } else {
            ""
        },
    };
    let style = cfg.sky.style.as_str();
    let base = cfg
        .sky
        .background
        .unwrap_or(if matches!(style, "random" | "black") {
            Rgb([0; 3])
        } else {
            Rgb([2, 4, 9])
        });
    let mut out = Painter::new(w, h, base, &cfg.scene.font)?;
    match style {
        "black" => (),
        "random" => chart.random(&mut out, base),
        _ => chart.draw_chart(&mut out),
    }
    let disk = maps.render_rgba(state, side, true)?;
    let [x, y] = center.map(|v| (v - side as f64 / 2.).floor() as i32);
    for (i, src) in disk.as_chunks::<4>().0.iter().enumerate() {
        let Some(p) = out.pixel(x + (i % side) as i32, y + (i / side) as i32) else {
            continue;
        };
        let alpha = src[3] as u32;
        for k in 0..3 {
            let lit = (src[k] as f64 * moon.tint.0[k] as f64 / 255. * moon.brightness)
                .round()
                .min(255.) as u32;
            p[k] = ((p[k] as u32 * (255 - alpha) + lit * alpha + 127) / 255) as u8;
        }
    }
    chart.annotate(&mut out, state, &info);
    Ok(out.canvas.take())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::calculate_state;

    #[test]
    fn catalog_and_geometry() -> Result<()> {
        assert_eq!(
            (CATALOG.0.len(), CATALOG.1.len(), CATALOG.2.len()),
            (5044, 88, 89)
        );
        let state = calculate_state(Some("2026-12-27T15:46:00Z"), None)?;
        let info = state.sky_info(true)?;
        assert_eq!(info.name, "Leo");
        assert!((info.age - 18.620).abs() < 0.001);
        assert!(info.events.is_empty());
        let local = calculate_state(Some("2026-12-28T17:00:00Z"), Some([52.52, 13.405]))?;
        assert!(local.sky_info(true)?.events[0].contains("12-28  21:09 UTC"));
        Ok(())
    }

    #[test]
    fn template_and_validation() -> Result<()> {
        let mut cfg = Design::load(None)?;
        cfg.validate()?;
        assert_eq!((cfg.scene.width, cfg.scene.height), (3200, 2000));
        assert_eq!(cfg.moon.map_size, "8k");
        cfg.sky.style = "random".into();
        cfg.constellations.highlight = true;
        assert!(cfg.validate().is_err());
        cfg.constellations.highlight = false;
        cfg.moon.x = f64::NAN;
        assert!(cfg.validate().is_err());
        Ok(())
    }

    #[test]
    fn projection_tracks_center() -> Result<()> {
        let cfg = Design::load(None)?;
        let chart = Chart {
            cfg: &cfg,
            basis: [[0., -1., 0.], [0., 0., 1.], [1., 0., 0.]],
            center: [120., 100.],
            radius: 50.,
            scale: 100.,
            active: "",
        };
        assert_eq!(chart.project([0., 0.]), Some(chart.center));
        assert!(chart.project([1., 0.]).unwrap()[0] < 120.);
        assert!(chart.project([0., 1.]).unwrap()[1] < 100.);
        assert!(chart.project([180., 0.]).is_none());
        Ok(())
    }
}

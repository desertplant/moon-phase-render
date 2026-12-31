use super::config::Rgb;
use ab_glyph::{point, Font, FontArc, ScaleFont};
use anyhow::{Context, Result};
use tiny_skia::{Color, Paint, PathBuilder, Pixmap, Stroke, Transform};

pub type Point = [f64; 2];
pub type Rect = [f64; 4];

pub struct Painter {
    pub canvas: Pixmap,
    font: FontArc,
}

impl Painter {
    pub fn new(w: u32, h: u32, background: Rgb, path: &str) -> Result<Self> {
        let font = if path.is_empty() {
            FontArc::try_from_slice(include_bytes!("../data/LiberationSans-Regular.ttf"))?
        } else {
            FontArc::try_from_vec(std::fs::read(path)?)?
        };
        let mut canvas = Pixmap::new(w, h).context("could not create scene canvas")?;
        let [r, g, b] = background.0;
        canvas.fill(Color::from_rgba8(r, g, b, 255));
        Ok(Self { canvas, font })
    }

    pub fn pixel(&mut self, x: i32, y: i32) -> Option<&mut [u8]> {
        let w = self.canvas.width() as i32;
        if x < 0 || y < 0 || x >= w || y >= self.canvas.height() as i32 {
            return None;
        }
        let offset = ((y * w + x) * 4) as usize;
        Some(&mut self.canvas.data_mut()[offset..offset + 3])
    }

    fn stroke(&mut self, builder: PathBuilder, width: f64, color: Rgb) {
        let Some(path) = builder.finish() else { return };
        let mut paint = Paint::default();
        let [r, g, b] = color.0;
        paint.set_color_rgba8(r, g, b, 255);
        let style = Stroke {
            width: width as f32,
            ..Stroke::default()
        };
        self.canvas
            .stroke_path(&path, &paint, &style, Transform::identity(), None);
    }

    pub fn line(&mut self, a: Point, b: Point, width: f64, color: Rgb) {
        let mut path = PathBuilder::new();
        path.move_to(a[0] as f32, a[1] as f32);
        path.line_to(b[0] as f32, b[1] as f32);
        self.stroke(path, width, color);
    }

    pub fn ring(&mut self, [x, y]: Point, r: f64, width: f64, color: Rgb) {
        let mut path = PathBuilder::new();
        path.push_circle(x as f32, y as f32, r as f32);
        self.stroke(path, width, color);
    }

    pub fn measure(&self, text: &str, size: f64) -> f64 {
        let font = self.font.as_scaled(size as f32);
        text.chars()
            .map(|ch| font.h_advance(font.glyph_id(ch)) as f64)
            .sum()
    }

    /// Left-aligned text at the requested baseline. Paint outlines first so a
    /// neighboring glyph never covers the foreground of the previous letter.
    pub fn text(
        &mut self,
        [left, baseline]: Point,
        text: &str,
        size: f64,
        color: Rgb,
        stroke: (u32, Rgb),
    ) -> Rect {
        let font = self.font.as_scaled(size as f32);
        let mut x = left as f32;
        let mut ink = Vec::new();
        for ch in text.chars() {
            let id = font.glyph_id(ch);
            let glyph = id.with_scale_and_position(size as f32, point(x, baseline as f32));
            if let Some(outline) = font.outline_glyph(glyph) {
                let b = outline.px_bounds();
                outline.draw(|i, j, coverage| {
                    if coverage > 0. {
                        ink.push((
                            b.min.x as i32 + i as i32,
                            b.min.y as i32 + j as i32,
                            coverage,
                        ));
                    }
                });
            }
            x += font.h_advance(id);
        }
        let radius = stroke.0 as i32;
        if radius > 0 {
            for &(i, j, a) in &ink {
                if a < 0.25 {
                    continue;
                }
                for dy in -radius..=radius {
                    for dx in -radius..=radius {
                        if dx * dx + dy * dy <= radius * radius {
                            if let Some(pixel) = self.pixel(i + dx, j + dy) {
                                pixel.copy_from_slice(&stroke.1 .0);
                            }
                        }
                    }
                }
            }
        }
        for (i, j, a) in ink {
            if let Some(pixel) = self.pixel(i, j) {
                for (p, c) in pixel.iter_mut().zip(color.0) {
                    *p = (*p as f32 * (1. - a) + c as f32 * a).round() as u8;
                }
            }
        }
        [left, baseline - size, x as f64, baseline + size * 0.25]
    }
}

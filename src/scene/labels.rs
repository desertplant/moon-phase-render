use super::{
    dot,
    paint::{Painter, Point, Rect},
    Chart, CATALOG,
};
use crate::{SkyInfo, State};

fn size(value: u32, automatic: f64) -> f64 {
    if value == 0 {
        automatic.round_ties_even()
    } else {
        value as f64
    }
}

impl Chart<'_> {
    pub fn annotate(&self, out: &mut Painter, state: &State, info: &SkyInfo) {
        let c = &self.cfg.scene;
        let short = c.width.min(c.height) as f64;
        if self.cfg.features.enabled {
            let f = &self.cfg.features;
            let unit = size(f.size, (short / 60.).max(10.));
            let eye = state.view();
            let [x, y, z] = eye;
            let [a, b, d] = state.camera_up;
            let right = [b * z - d * y, d * x - a * z, a * y - b * x];
            for mark in &f.craters {
                let (s, c) = mark.latitude.to_radians().sin_cos();
                let (v, u) = mark.longitude.to_radians().sin_cos();
                let n = [c * u, c * v, s];
                if dot(n, eye) <= 0. {
                    continue;
                }
                let x = self.center[0] + self.radius * dot(n, right);
                let y = self.center[1] - self.radius * dot(n, state.camera_up);
                let r = (self.radius * f.radius).max(3.);
                out.ring([x, y], r, (r / 8.).max(1.), f.ring_color);
                let left = x - out.measure(&mark.name, unit) / 2.;
                out.text(
                    [left, y + r + 3. + unit],
                    &mark.name,
                    unit,
                    f.text_color,
                    ((unit as u32 / 12).max(1), f.stroke),
                );
            }
        }
        let mut occupied = Vec::new();
        self.caption(out, state, info, &mut occupied);
        if self.cfg.sky.style == "labeled" {
            self.labels(out, &mut occupied);
        }
    }

    fn caption(&self, out: &mut Painter, state: &State, info: &SkyInfo, occupied: &mut Vec<Rect>) {
        let style = &self.cfg.caption;
        let scene = &self.cfg.scene;
        let (w, h) = (scene.width as f64, scene.height as f64);
        let highlight = !self.active.is_empty();
        let detailed = style.mode == "details";
        if style.mode == "none" && !highlight {
            return;
        }
        let scale = (h / 3640.).max((w / 5461.).min(h / 3072.));
        let compact = !detailed && !highlight;
        let (mut x, mut y, automatic) = if compact {
            (
                w - (164. * scale).round(),
                (h / 2. + 1218. * scale).round(),
                (50. * scale).max(9.).min((w / 14.).floor()),
            )
        } else {
            (w * 0.965, h * 0.945, (w.min(h) / 60.).max(10.))
        };
        if style.x >= 0. {
            x = style.x * w;
        }
        if style.y >= 0. {
            y = style.y * h;
        }
        let unit = size(style.size, automatic);
        let percent = 100. * state.illumination_fraction;
        let distance = state
            .observer_distance_km
            .unwrap_or(state.earth_distance_km)
            .round() as u64;
        let distance = format!("{},{:03} km", distance / 1000, distance % 1000);
        let mut lines = Vec::new();
        if !compact {
            lines.push(format!("Moon in {}", info.name));
        }
        if detailed {
            lines.push(format!(
                "{percent:.1}% illuminated   /   {:.1} days",
                info.age
            ));
            lines.push(distance);
            lines.extend(info.events.iter().cloned());
        } else if style.mode == "phase" {
            lines.push(
                style
                    .text
                    .replace("{phase}", &format!("{percent:.2}%"))
                    .replace("{age}", &format!("{:.3}", info.age))
                    .replace("{date}", &state.timestamp_utc[..10])
                    .replace("{distance}", &distance)
                    .replace("{constellation}", &info.name),
            );
        }
        y -= (lines.len() - 1) as f64 * unit * 1.45;
        if highlight {
            self.key(out, [x, y - 2. * unit], unit);
            occupied.push([x - 9. * unit, y - 8. * unit, x + unit, y]);
        }
        for (i, text) in lines.iter().enumerate() {
            let color = if highlight && i == 0 {
                self.cfg.constellations.accent
            } else if compact {
                style.color
            } else {
                style.details_color
            };
            let left = x - out.measure(text, unit);
            occupied.push(out.text(
                [left, y],
                text,
                unit,
                color,
                (scene.stroke_width, scene.stroke),
            ));
            y += unit * 1.45;
        }
    }

    fn key(&self, out: &mut Painter, [x, y]: Point, unit: f64) {
        let Some(paths) = CATALOG.1.get(self.active) else {
            return;
        };
        let style = &self.cfg.constellations;
        let mut min = [f64::INFINITY; 2];
        let mut max = [f64::NEG_INFINITY; 2];
        for p in paths.iter().flatten().filter_map(|&p| self.project(p)) {
            for i in 0..2 {
                min[i] = min[i].min(p[i]);
                max[i] = max[i].max(p[i]);
            }
        }
        let scale =
            (8. * unit / (max[0] - min[0]).max(1.)).min(5. * unit / (max[1] - min[1]).max(1.));
        for path in paths {
            let mut last = None;
            for p in path.iter().filter_map(|&p| self.project(p)) {
                let next = [x + (p[0] - max[0]) * scale, y + (p[1] - max[1]) * scale];
                if let Some(prev) = last {
                    out.line(prev, next, (unit / 14.).max(1.), style.key_line);
                }
                out.ring(
                    next,
                    (unit / 18.).max(0.5),
                    (unit / 9.).max(1.),
                    style.key_star,
                );
                last = Some(next);
            }
        }
    }

    fn labels(&self, out: &mut Painter, occupied: &mut Vec<Rect>) {
        let style = &self.cfg.constellations;
        let scene = &self.cfg.scene;
        let (w, h) = (scene.width as f64, scene.height as f64);
        let unit = size(style.label_size, (w.min(h) / 68.).max(9.));
        let pad = (unit / 3.).max(2.);
        for (symbol, name, ra, dec) in &CATALOG.2 {
            let mut points = Vec::new();
            for (index, path) in CATALOG.1[symbol].iter().enumerate() {
                if symbol == "Ser" && (index == 0) != name.ends_with("Caput") {
                    continue;
                }
                for segment in path.windows(2) {
                    if let (Some(a), Some(b)) = (self.project(segment[0]), self.project(segment[1]))
                    {
                        for i in 0..=4 {
                            let p = std::array::from_fn(|k| a[k] + (b[k] - a[k]) * i as f64 / 4.);
                            if self.visible(p)
                                && (p[0] - self.center[0]).hypot(p[1] - self.center[1])
                                    > self.radius
                            {
                                points.push(p);
                            }
                        }
                    }
                }
            }
            if points.is_empty() {
                continue;
            }
            let tw = out.measure(name, unit);
            let half = tw / 2. + pad;
            let height = unit / 2. + pad;
            if 2. * (half + height) > w || 4. * height > h {
                continue;
            }
            let mean = std::array::from_fn(|k| {
                points.iter().map(|p| p[k]).sum::<f64>() / points.len() as f64
            });
            let candidates = self
                .project([*ra, *dec])
                .into_iter()
                .chain([mean])
                .chain(points.into_iter().step_by(5));
            let mut selected = None;
            'place: for p in candidates.filter(|p| self.visible(*p)) {
                let x = p[0].clamp(half + height, w - half - height);
                for offset in [0., -2., 2., -4., 4.] {
                    let y = (p[1] + offset * height).clamp(2. * height, h - 2. * height);
                    let dx = ((x - self.center[0]).abs() - half).max(0.);
                    let dy = ((y - self.center[1]).abs() - height).max(0.);
                    if dx.hypot(dy) <= self.radius
                        || occupied.iter().any(|&[l, t, r, b]| {
                            x + half > l && x - half < r && y + height > t && y - height < b
                        })
                    {
                        continue;
                    }
                    // Prefer a gap over obscuring a bright star or figure.
                    selected.get_or_insert([x, y]);
                    if ((y - height) as i32..(y + height) as i32).any(|j| {
                        ((x - half) as i32..(x + half) as i32)
                            .any(|i| out.pixel(i, j).is_some_and(|p| p[2] >= 95))
                    }) {
                        continue;
                    }
                    selected = Some([x, y]);
                    break 'place;
                }
            }
            if let Some([x, y]) = selected {
                occupied.push([x - half, y - height, x + half, y + height]);
                let color = if symbol == self.active {
                    style.accent
                } else {
                    style.label_color
                };
                out.text(
                    [x - tw / 2., y + unit * 0.32],
                    name,
                    unit,
                    color,
                    (scene.stroke_width, scene.stroke),
                );
            }
        }
    }
}

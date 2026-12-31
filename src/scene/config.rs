use anyhow::{ensure, Context, Result};
use serde::Deserialize;
use std::path::Path;

pub const TEMPLATE: &str = include_str!("../data/scene.toml");

#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(try_from = "String")]
pub struct Rgb(pub [u8; 3]);

impl TryFrom<String> for Rgb {
    type Error = &'static str;
    fn try_from(s: String) -> Result<Self, Self::Error> {
        if let Some(hex) = s
            .strip_prefix('#')
            .filter(|v| v.len() == 6 && v.bytes().all(|b| b.is_ascii_hexdigit()))
        {
            let [_, r, g, b] = u32::from_str_radix(hex, 16)
                .map_err(|_| "invalid RGB")?
                .to_be_bytes();
            return Ok(Self([r, g, b]));
        }
        Err("expected #RRGGBB")
    }
}

fn automatic<'de, D: serde::Deserializer<'de>>(d: D) -> Result<Option<Rgb>, D::Error> {
    let value = String::deserialize(d)?;
    if value == "auto" {
        Ok(None)
    } else {
        value.try_into().map(Some).map_err(serde::de::Error::custom)
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Design {
    pub scene: Canvas,
    pub moon: Moon,
    pub sky: Sky,
    pub stars: Stars,
    pub constellations: Figures,
    pub caption: Caption,
    pub features: Features,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Canvas {
    pub width: u32,
    pub height: u32,
    pub date: String,
    pub location: Vec<f64>,
    pub offline: bool,
    pub font: String,
    pub stroke: Rgb,
    pub stroke_width: u32,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Moon {
    pub x: f64,
    pub y: f64,
    pub diameter: f64,
    pub brightness: f64,
    pub tint: Rgb,
    pub map_size: String,
    pub elevation_size: String,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Sky {
    pub style: String,
    #[serde(deserialize_with = "automatic")]
    pub background: Option<Rgb>,
    pub field_of_view: f64,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Stars {
    pub brightness: f64,
    pub size: f64,
    #[serde(deserialize_with = "automatic")]
    pub color: Option<Rgb>,
    pub glow: f64,
    pub magnitude_limit: f64,
    pub seed: u32,
    pub density: f64,
    pub blur: f64,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Figures {
    pub highlight: bool,
    pub line_color: Rgb,
    pub labeled_color: Rgb,
    pub highlight_color: Rgb,
    pub line_width: f64,
    pub label_color: Rgb,
    pub label_size: u32,
    pub accent: Rgb,
    pub key_line: Rgb,
    pub key_star: Rgb,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Caption {
    pub mode: String,
    pub text: String,
    pub color: Rgb,
    pub details_color: Rgb,
    pub size: u32,
    pub x: f64,
    pub y: f64,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Features {
    pub enabled: bool,
    pub ring_color: Rgb,
    pub text_color: Rgb,
    pub stroke: Rgb,
    pub size: u32,
    pub radius: f64,
    pub craters: Vec<Crater>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Crater {
    pub name: String,
    pub latitude: f64,
    pub longitude: f64,
}

impl Design {
    pub fn load(path: Option<&Path>) -> Result<Self> {
        Ok(Self::settings(path, None)?.try_into()?)
    }

    pub(crate) fn settings(path: Option<&Path>, patch: Option<toml::Table>) -> Result<toml::Table> {
        let mut defaults: toml::Table = toml::from_str(TEMPLATE)?;
        let file = path
            .map(|p| -> Result<toml::Table> {
                Ok(toml::from_str(
                    &std::fs::read_to_string(p).with_context(|| p.display().to_string())?,
                )?)
            })
            .transpose()?;
        for input in [file, patch].into_iter().flatten() {
            for (section, keys) in input {
                let group = defaults
                    .get_mut(&section)
                    .and_then(toml::Value::as_table_mut)
                    .with_context(|| format!("unknown scene section: {section}"))?;
                for (key, value) in keys.as_table().context("expected a TOML table")? {
                    ensure!(
                        group.contains_key(key),
                        "unknown scene setting: {section}.{key}"
                    );
                    group.insert(key.clone(), value.clone());
                }
            }
        }
        if let Some(dir) = path.and_then(Path::parent) {
            if let Some(font) = defaults["scene"]["font"].as_str().filter(|s| !s.is_empty()) {
                defaults["scene"]["font"] = dir.join(font).to_string_lossy().into_owned().into();
            }
        }
        if let Some(n) = defaults["moon"]["elevation_size"].as_integer() {
            defaults["moon"]["elevation_size"] = n.to_string().into();
        }
        Ok(defaults)
    }

    pub fn state(&self) -> Result<crate::State> {
        self.validate()?;
        let mut date = self.scene.date.clone();
        if date.is_ascii()
            && date.as_bytes().get(10) == Some(&b'T')
            && date.len() >= 16
            && matches!(date.as_bytes().get(16), None | Some(b'Z' | b'+' | b'-'))
        {
            date.insert_str(16, ":00");
        }
        crate::calculate_state(
            (!date.is_empty()).then_some(&date),
            self.scene.location.as_slice().try_into().ok(),
        )
    }

    pub fn maps(&self, path: Option<&Path>, quiet: bool) -> Result<crate::Maps> {
        self.validate()?;
        let color = self.moon.map_size.as_str();
        let elevation = match (color, self.moon.elevation_size.as_str()) {
            ("4k", "auto") => "16",
            (_, other) => other,
        };
        crate::cache::load(color, elevation, path, self.scene.offline, quiet)
    }

    pub fn validate(&self) -> Result<()> {
        crate::cache::profile(&self.moon.map_size, &self.moon.elevation_size)?;
        let s = &self.scene;
        ensure!(
            s.font.is_empty() || Path::new(&s.font).is_file(),
            "font not found: {}",
            s.font
        );
        ensure!(
            (160..=8192).contains(&s.width) && (160..=8192).contains(&s.height),
            "use dimensions between 160 and 8192"
        );
        ensure!(
            s.location.is_empty()
                || matches!(s.location.as_slice(), [lat,lon] if lat.abs()<=90. && lon.abs()<=180.),
            "invalid location"
        );
        ensure!(
            matches!(
                self.sky.style.as_str(),
                "stars" | "labeled" | "constellations" | "random" | "black"
            ),
            "invalid sky style"
        );
        ensure!(
            !self.constellations.highlight
                || matches!(self.sky.style.as_str(), "labeled" | "constellations"),
            "highlight requires a constellation chart"
        );
        ensure!(
            matches!(self.caption.mode.as_str(), "phase" | "none" | "details"),
            "invalid caption mode"
        );
        ensure!(
            self.caption.size <= 256
                && self.constellations.label_size <= 256
                && self.features.size <= 256
                && s.stroke_width <= 16,
            "invalid font or stroke size"
        );
        ensure!(
            [self.caption.x, self.caption.y]
                .iter()
                .all(|v| *v == -1. || (0.0..=1.0).contains(v)),
            "invalid caption position"
        );
        ensure!(
            (0.01..=1.).contains(&self.moon.diameter)
                && (0.0..=1.).contains(&self.moon.x)
                && (0.0..=1.).contains(&self.moon.y)
                && (0.0..=8.).contains(&self.moon.brightness),
            "invalid Moon scale, center or brightness"
        );
        let stars = &self.stars;
        ensure!(
            (10.0..=170.).contains(&self.sky.field_of_view)
                && (0.0..=10.).contains(&self.constellations.line_width)
                && (0.0..=8.).contains(&stars.brightness)
                && (0.1..=4.).contains(&stars.size)
                && (0.0..=1.).contains(&stars.glow)
                && (-5.0..=10.).contains(&stars.magnitude_limit)
                && (0.0..=0.1).contains(&stars.density)
                && (0.0..=10.).contains(&stars.blur),
            "invalid sky parameters"
        );
        ensure!(
            (0.001..=0.5).contains(&self.features.radius)
                && self.features.craters.iter().all(|c| !c.name.is_empty()
                    && c.latitude.abs() <= 90.
                    && c.longitude.abs() <= 180.),
            "invalid landmark"
        );
        Ok(())
    }
}

//! Geometric common-instant lunar state, compatible with Python schemas 1–3.
use anyhow::{ensure, Context, Result};
use astronomy_engine_bindings as astro;
use chrono::{DateTime, Datelike, SecondsFormat, Timelike, Utc};
use serde::{Deserialize, Serialize};
use std::sync::Mutex;

const AU_KM: f64 = 149_597_870.7;
const FRAME: &str = "MOON_FIXED_IAU_EAST";
const GEO: &str = "geometric_geocentric_common_instant";
const TOPO: &str = "geometric_topocentric_common_instant";
const NORTH: Vec3 = [0., 0., 1.];
type Vec3 = [f64; 3];

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct Coordinates {
    pub longitude_deg: f64,
    pub latitude_deg: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct State {
    pub schema_version: u8,
    pub timestamp_utc: String,
    pub provider: String,
    pub provider_version: String,
    pub frame: String,
    pub geometry: String,
    pub north_reference: String,
    pub sun_direction: Vec3,
    pub earth_direction: Vec3,
    pub camera_up: Vec3,
    pub earth_distance_km: f64,
    pub sun_distance_km: f64,
    pub illumination_fraction: f64,
    pub sub_earth: Coordinates,
    pub sub_solar: Coordinates,
    pub axis_position_angle_deg: f64,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub location: Option<[f64; 2]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sky_basis: Option<[Vec3; 3]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub observer_direction: Option<Vec3>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub observer_distance_km: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub sub_observer: Option<Coordinates>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub axis_image_angle_deg: Option<f64>,
}

fn timestamp(input: &str, explicit: bool) -> Result<DateTime<Utc>> {
    // Match the Python API rather than accepting chrono's more permissive forms.
    ensure!(input.is_ascii(), "expected an ISO date or timestamp");
    let mut iso = input.to_owned();
    if !explicit && iso.len() == 10 {
        iso.push_str("T12:00:00Z");
    }
    let bytes = iso.as_bytes();
    ensure!(
        bytes.len() >= 19
            && bytes[4] == b'-'
            && bytes[7] == b'-'
            && bytes[10] == b'T'
            && bytes[13] == b':'
            && bytes[16] == b':',
        "use YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS[.ffffff][Z|±HH:MM]"
    );
    let mut end = 19;
    if bytes.get(end) == Some(&b'.') {
        end += 1;
        while bytes.get(end).is_some_and(u8::is_ascii_digit) {
            end += 1;
        }
        ensure!((21..=26).contains(&end), "expected 1–6 fractional digits");
    }
    if end == iso.len() && !explicit {
        iso.push('Z');
    }
    let zone = &iso[end..];
    ensure!(
        zone == "Z" || (zone.len() == 6 && zone.starts_with(['+', '-']) && &zone[3..4] == ":"),
        "expected Z or signed UTC offset"
    );
    let t = DateTime::parse_from_rfc3339(&iso)?.with_timezone(&Utc);
    ensure!(
        !iso.starts_with("0000")
            && (1..=9999).contains(&t.year())
            && t.nanosecond() < 1_000_000_000,
        "invalid year or leap second"
    );
    Ok(t)
}

fn dot(a: Vec3, b: Vec3) -> f64 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}

fn cross([x, y, z]: Vec3, [a, b, c]: Vec3) -> Vec3 {
    [y * c - z * b, z * a - x * c, x * b - y * a]
}

fn length(v: Vec3) -> f64 {
    dot(v, v).sqrt()
}

fn unit(v: Vec3) -> Result<Vec3> {
    let n = length(v);
    ensure!(n.is_finite() && n > 1e-15, "degenerate vector");
    Ok(v.map(|x| x / n))
}

fn coordinates([x, y, z]: Vec3) -> Coordinates {
    Coordinates {
        longitude_deg: y.atan2(x).to_degrees(),
        latitude_deg: z.clamp(-1., 1.).asin().to_degrees(),
    }
}

fn fraction(sun: Vec3, view: Vec3) -> f64 {
    (1. + dot(sun, view).clamp(-1., 1.)) / 2.
}

fn valid_location([lat, lon]: [f64; 2]) -> bool {
    lat.abs() <= 90. && lon.abs() <= 180.
}

impl State {
    pub fn view(&self) -> Vec3 {
        self.observer_direction.unwrap_or(self.earth_direction)
    }

    pub fn validate(&self) -> Result<()> {
        ensure!(
            self.frame == FRAME && (1..=3).contains(&self.schema_version),
            "unsupported lunar frame or schema"
        );
        timestamp(&self.timestamp_utc, true)?;
        ensure!(
            !self.provider.is_empty() && !self.provider_version.is_empty(),
            "missing provider information"
        );
        if self.schema_version == 1 {
            ensure!(
                self.geometry == GEO && self.location.is_none() && self.north_reference == "J2000",
                "invalid geocentric metadata"
            );
        } else {
            ensure!(
                self.geometry == TOPO
                    && self.location.is_some_and(valid_location)
                    && matches!(
                        self.north_reference.as_str(),
                        "local_zenith" | "J2000_fallback"
                    )
                    && self.sky_basis.is_some(),
                "invalid topocentric metadata"
            );
        }
        if let Some(basis) = self.sky_basis {
            for (i, a) in basis.iter().enumerate() {
                for (j, b) in basis.iter().enumerate() {
                    let expected = if i == j { 1. } else { 0. };
                    ensure!(
                        (dot(*a, *b) - expected).abs() <= 1e-6,
                        "sky basis must be orthonormal"
                    );
                }
            }
            ensure!(
                (dot(cross(basis[0], basis[1]), basis[2]) + 1.).abs() <= 1e-6,
                "incorrect sky basis handedness"
            );
        }
        let observer = [
            self.observer_direction.is_some(),
            self.observer_distance_km.is_some(),
            self.sub_observer.is_some(),
            self.axis_image_angle_deg.is_some(),
        ];
        ensure!(
            observer == [true; 4] || (self.schema_version != 3 && observer == [false; 4]),
            "incomplete observer geometry"
        );
        let view = self.view();
        for v in [
            self.sun_direction,
            self.earth_direction,
            self.camera_up,
            view,
        ] {
            ensure!((length(v) - 1.).abs() <= 1e-6, "expected unit vectors");
        }
        ensure!(
            dot(self.camera_up, view).abs() <= 1e-6,
            "camera up must be perpendicular to view"
        );
        let distance = self.observer_distance_km.unwrap_or(self.earth_distance_km);
        for d in [self.earth_distance_km, self.sun_distance_km, distance] {
            ensure!(
                d.is_finite() && d > 1737.4,
                "distance must be outside the Moon"
            );
        }
        if self.schema_version == 1 {
            ensure!(
                view.iter()
                    .zip(self.earth_direction)
                    .all(|(a, b)| (a - b).abs() <= 1e-6)
                    && (distance - self.earth_distance_km).abs() <= 1e-9 * distance,
                "geocentric observer must match Earth"
            );
        }
        ensure!(
            (0.0..=1.0).contains(&self.illumination_fraction)
                && (self.illumination_fraction - fraction(self.sun_direction, view)).abs() <= 1e-6,
            "inconsistent illumination"
        );
        ensure!(
            self.axis_position_angle_deg.is_finite()
                && self.axis_image_angle_deg.is_none_or(f64::is_finite),
            "invalid axis angle"
        );
        for p in [
            self.sub_solar,
            self.sub_earth,
            self.sub_observer.unwrap_or(self.sub_earth),
        ] {
            ensure!(
                valid_location([p.latitude_deg, p.longitude_deg]),
                "invalid selenographic coordinates"
            );
        }
        Ok(())
    }
}

static ENGINE: Mutex<()> = Mutex::new(());

/// Observing information for the chart, based on the exact camera saved with the disk.
pub struct SkyInfo {
    pub name: String,
    pub symbol: String,
    pub age: f64,
    pub events: Vec<String>,
}

impl State {
    pub fn sky_info(&self, events: bool) -> Result<SkyInfo> {
        self.validate()?;
        let [x, y, z] = self
            .sky_basis
            .context("sky_basis is required for a scene")?[2];
        let t = timestamp(&self.timestamp_utc, true)?;
        let _guard = ENGINE
            .lock()
            .map_err(|_| anyhow::anyhow!("Astronomy Engine unavailable"))?;
        // SAFETY: provider calls are serialized. On success the constellation
        // strings refer to NUL-terminated static entries in Astronomy Engine.
        unsafe {
            let time = astro::Astronomy_MakeTime(
                t.year(),
                t.month() as i32,
                t.day() as i32,
                t.hour() as i32,
                t.minute() as i32,
                t.second() as f64 + t.timestamp_subsec_micros() as f64 / 1e6,
            );
            let ra = y.atan2(x).to_degrees().rem_euclid(360.) / 15.;
            let info = astro::Astronomy_Constellation(ra, z.atan2(x.hypot(y)).to_degrees());
            let phase = astro::Astronomy_SearchMoonPhase(0., time, -32.);
            ensure!(
                info.status == astro::astro_status_t_ASTRO_SUCCESS
                    && phase.status == astro::astro_status_t_ASTRO_SUCCESS,
                "could not calculate constellation or lunar age"
            );
            let mut rows = Vec::new();
            if let Some([lat, lon]) = self.location.filter(|_| events) {
                let site = astro::Astronomy_MakeObserver(lat, lon, 0.);
                for (title, direction) in [
                    ("Moonrise", astro::astro_direction_t_DIRECTION_RISE),
                    ("Moonset", astro::astro_direction_t_DIRECTION_SET),
                ] {
                    let event = astro::Astronomy_SearchRiseSetEx(
                        astro::astro_body_t_BODY_MOON,
                        site,
                        direction,
                        time,
                        2.,
                        0.,
                    );
                    let stamp = if event.status == astro::astro_status_t_ASTRO_SUCCESS {
                        let utc = astro::Astronomy_UtcFromTime(event.time);
                        format!(
                            "{:02}-{:02}  {:02}:{:02} UTC",
                            utc.month, utc.day, utc.hour, utc.minute
                        )
                    } else {
                        "none within 48h".into()
                    };
                    rows.push(format!("{title}   {stamp}"));
                }
            }
            Ok(SkyInfo {
                name: std::ffi::CStr::from_ptr(info.name).to_str()?.into(),
                symbol: std::ffi::CStr::from_ptr(info.symbol).to_str()?.into(),
                age: time.ut - phase.time.ut,
                events: rows,
            })
        }
    }
}

/// Compute a J2000 north-up view or a local zenith-up sea-level view.
pub fn calculate_state(date: Option<&str>, location: Option<[f64; 2]>) -> Result<State> {
    ensure!(
        location.is_none_or(valid_location),
        "latitude/longitude must be within ±90/±180 degrees"
    );
    let t = match date {
        Some(s) => timestamp(s, false)?,
        None => Utc::now(),
    };
    let precision = if t.timestamp_subsec_micros() == 0 {
        SecondsFormat::Secs
    } else {
        SecondsFormat::Micros
    };
    let seconds = t.second() as f64 + t.timestamp_subsec_micros() as f64 / 1e6;
    // The C provider maintains process-global state. Serialize only the ephemeris
    // calls, not the parallel renderer. Pointers below refer to a live local time.

    let _guard = ENGINE
        .lock()
        .map_err(|_| anyhow::anyhow!("Astronomy Engine unavailable"))?;
    let vector = |v: astro::astro_vector_t| -> Result<Vec3> {
        ensure!(
            v.status == astro::astro_status_t_ASTRO_SUCCESS,
            "Astronomy Engine vector error {}",
            v.status
        );
        Ok([v.x, v.y, v.z])
    };
    let (moon, earth, axis, observer, mut vertical) = unsafe {
        let mut time = astro::Astronomy_MakeTime(
            t.year(),
            t.month() as i32,
            t.day() as i32,
            t.hour() as i32,
            t.minute() as i32,
            seconds,
        );
        let moon = vector(astro::Astronomy_GeoMoon(time))?;
        let earth = vector(astro::Astronomy_HelioVector(
            astro::astro_body_t_BODY_EARTH,
            time,
        ))?;
        let axis = astro::Astronomy_RotationAxis(astro::astro_body_t_BODY_MOON, &mut time);
        ensure!(
            axis.status == astro::astro_status_t_ASTRO_SUCCESS,
            "lunar rotation failed"
        );
        let (observer, vertical) = if let Some([lat, lon]) = location {
            let site = astro::Astronomy_MakeObserver(lat, lon, 0.);
            let observer = vector(astro::Astronomy_ObserverVector(
                &mut time,
                site,
                astro::astro_equator_date_t_EQUATOR_J2000,
            ))?;
            let hor = astro::Astronomy_Rotation_HOR_EQJ(&mut time, site);
            ensure!(
                hor.status == astro::astro_status_t_ASTRO_SUCCESS,
                "local rotation failed"
            );
            (observer, hor.rot[2])
        } else {
            ([0.; 3], NORTH)
        };
        (moon, earth, axis, observer, vertical)
    };
    drop(_guard);

    let (sr, cr) = (axis.ra * 15.).to_radians().sin_cos();
    let (sd, cd) = axis.dec.to_radians().sin_cos();
    let (sw, cw) = axis.spin.rem_euclid(360.).to_radians().sin_cos();
    let rotate = |[x, y, z]: Vec3| {
        let q = cr * x + sr * y;
        let u = -sr * x + cr * y;
        let v = -sd * q + cd * z;
        [cw * u + sw * v, -sw * u + cw * v, cd * q + sd * z]
    };
    let solar = std::array::from_fn(|i| -earth[i] - moon[i]);
    let toward = std::array::from_fn(|i| observer[i] - moon[i]);
    let sun = unit(rotate(solar))?;
    let geo = unit(rotate(moon.map(|x| -x)))?;
    let view = unit(rotate(toward))?;
    let forward = unit(toward.map(|x| -x))?;
    let mut reference = if location.is_some() {
        "local_zenith"
    } else {
        "J2000"
    };
    if length(cross(forward, vertical)) < 1e-8 {
        vertical = if forward[2].abs() < 0.99 {
            NORTH
        } else {
            [1., 0., 0.]
        };
        reference = "J2000_fallback";
    }
    let right = unit(cross(forward, vertical))?;
    let up = cross(right, forward);
    let north = rotate(NORTH);
    let geo_up = unit(std::array::from_fn(|i| north[i] - dot(north, geo) * geo[i]))?;
    let camera_up = if location.is_some() {
        unit(rotate(up))?
    } else {
        geo_up
    };
    let angle = |up: Vec3, eye| (-cross(up, eye)[2]).atan2(up[2]).to_degrees();
    let state = State {
        schema_version: if location.is_some() { 3 } else { 1 },
        timestamp_utc: t.to_rfc3339_opts(precision, true),
        provider: "Astronomy Engine".into(),
        provider_version: "2.1.19".into(),
        frame: FRAME.into(),
        geometry: if location.is_some() { TOPO } else { GEO }.into(),
        north_reference: reference.into(),
        location,
        sky_basis: Some([right, up, forward]),
        sun_direction: sun,
        earth_direction: geo,
        camera_up,
        earth_distance_km: length(moon) * AU_KM,
        sun_distance_km: length(solar) * AU_KM,
        illumination_fraction: fraction(sun, view),
        sub_earth: coordinates(geo),
        sub_solar: coordinates(sun),
        axis_position_angle_deg: angle(geo_up, geo),
        observer_direction: Some(view),
        observer_distance_km: Some(length(toward) * AU_KM),
        sub_observer: Some(coordinates(view)),
        axis_image_angle_deg: Some(angle(camera_up, view)),
    };
    state.validate().context("invalid calculated state")?;
    Ok(state)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn timestamps() {
        for s in [
            "2026-12-17",
            "2026-12-17T12:00:00",
            "2026-12-17T13:00:00+01:00",
        ] {
            assert_eq!(
                calculate_state(Some(s), None).unwrap().timestamp_utc,
                "2026-12-17T12:00:00Z"
            );
        }
        for s in [
            "2026-02-29",
            "2020-01-01T10:00",
            "2020-01-01T10:00:60Z",
            "2020-01-01T10:00:00.1234567",
            "2020-01-01T10:00:00+00:60",
        ] {
            assert!(timestamp(s, false).is_err(), "{s}");
        }
    }

    #[test]
    fn reference_and_replay() -> Result<()> {
        let mut state = calculate_state(Some("2024-01-01T00:00:00Z"), None)?;
        assert!((state.illumination_fraction * 100. - 78.03).abs() < 0.02);
        assert!((state.earth_distance_km - 404634.).abs() < 100.);
        assert!((state.axis_position_angle_deg - 20.699).abs() < 0.02);
        state.illumination_fraction = 0.;
        assert!(state.validate().is_err());
        let mut local = calculate_state(Some("2024-01-01"), Some([-33.87, 151.21]))?;
        local.observer_direction = None;
        assert!(local.validate().is_err());
        Ok(())
    }
}

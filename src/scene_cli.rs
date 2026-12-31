use crate::{
    cache,
    output::{self, Output},
    scene::{self, Design},
};
use anyhow::{ensure, Result};
use clap::Args;
use std::path::PathBuf;

#[derive(Args)]
pub struct SceneOptions {
    /// Load a partial or complete TOML design. Explicit flags win.
    #[arg(long)]
    config: Option<PathBuf>,
    /// Write a new design template and exit.
    #[arg(long)]
    write_config: Option<PathBuf>,
    /// Display the sky and font licenses.
    #[arg(long)]
    licenses: bool,
    #[arg(long)]
    date: Option<String>,
    #[arg(long,num_args=2,allow_negative_numbers=true,value_names=["LAT","LON"])]
    location: Option<Vec<f64>>,
    #[arg(long,num_args=2,value_names=["WIDTH","HEIGHT"])]
    size: Option<Vec<u32>>,
    #[arg(long,value_parser=["constellations","labeled","stars","black","random"])]
    sky: Option<String>,
    #[arg(long, value_parser = ["rust"], hide = true)]
    backend: Option<String>,
    /// Surface detail (default: 8k). Use 2k for the bundled offline maps.
    #[arg(long)]
    map_size: Option<String>,
    #[arg(long)]
    elevation_size: Option<String>,
    #[arg(long)]
    assets_dir: Option<PathBuf>,
    #[arg(long, conflicts_with = "no_offline")]
    offline: bool,
    #[arg(long)]
    no_offline: bool,
    #[arg(long, conflicts_with = "no_features")]
    features: bool,
    #[arg(long)]
    no_features: bool,
    #[arg(long, conflicts_with = "no_highlight")]
    highlight: bool,
    #[arg(long)]
    no_highlight: bool,
    #[arg(long, conflicts_with = "no_caption")]
    details: bool,
    #[arg(long)]
    no_caption: bool,
    #[arg(long, default_value = "renders/scene.png")]
    output: PathBuf,
    /// Lunar state JSON (defaults to the PNG path with a .json extension).
    #[arg(long)]
    state_output: Option<PathBuf>,
    #[arg(long)]
    quiet: bool,
}

impl SceneOptions {
    pub fn run(self) -> Result<()> {
        if self.licenses {
            println!("{}\n{}", scene::SKY_LICENSE, scene::FONT_LICENSE);
            return Ok(());
        }
        if let Some(path) = self.write_config {
            output::write_template(&path)?;
            return Ok(());
        }
        let config = self.config.as_deref().map(cache::expand).transpose()?;
        let mut cfg = Design::load(config.as_deref())?;
        let c = &mut cfg.scene;
        if let Some(size) = self.size {
            c.width = size[0];
            c.height = size[1];
        }
        if let Some(location) = self.location {
            c.location = location;
        }
        if let Some(date) = self.date {
            c.date = date;
        }
        if let Some(sky) = self.sky {
            cfg.sky.style = sky;
        }
        if let Some(map) = self.map_size {
            cfg.moon.map_size = map;
        }
        if let Some(elevation) = self.elevation_size {
            cfg.moon.elevation_size = elevation;
        }
        if self.details {
            cfg.caption.mode = "details".into();
        }
        if self.no_caption {
            cfg.caption.mode = "none".into();
        }
        if self.highlight || self.no_highlight {
            cfg.constellations.highlight = self.highlight;
        }
        if self.features || self.no_features {
            cfg.features.enabled = self.features;
        }
        if self.offline || self.no_offline {
            c.offline = self.offline;
        }
        let state = cfg.state()?;
        let output = Output::new(&self.output, self.state_output.as_deref())?;
        if let Some(path) = config {
            let path = output::destination(&path)?;
            ensure!(
                path != output.image && path != output.state,
                "output would overwrite scene config"
            );
        }
        let maps = cfg.maps(self.assets_dir.as_deref(), self.quiet)?;
        let pixels = scene::render(&cfg, &state, &maps)?;
        let json = serde_json::to_string_pretty(&state)? + "\n";
        output.scene(cfg.scene.width, cfg.scene.height, &pixels, &json)?;
        if !self.quiet {
            output.report();
        }
        Ok(())
    }
}

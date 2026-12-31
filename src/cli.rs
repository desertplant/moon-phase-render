use crate::{
    cache::{self, atomic_write, expand, Settings},
    calculate_state,
    output::{destination, Disk},
    scene_cli, State,
};
use anyhow::{ensure, Result};
use clap::{Args, Parser, Subcommand};
use std::ffi::OsString;
use std::fs;
use std::path::PathBuf;

#[derive(Args)]
struct MapOptions {
    /// Override the saved map directory and bundled maps.
    #[arg(long)]
    assets_dir: Option<PathBuf>,
    /// Color detail: 2k, 4k, 8k, 16k, full.
    #[arg(long, default_value = "2k")]
    map_size: String,
    #[arg(long,default_value="auto",value_parser=["auto","4","16","64"])]
    elevation_size: String,
}

#[derive(Subcommand)]
enum Command {
    /// Compose a complete wallpaper from a TOML design and/or flags.
    Scene(Box<scene_cli::SceneOptions>),
    /// Download and verify a map set.
    SetupAssets {
        #[command(flatten)]
        maps: MapOptions,
        #[arg(long)]
        force: bool,
        #[arg(long)]
        quiet: bool,
    },
    /// Report cache usage without downloading.
    AssetsInfo {
        #[arg(long)]
        assets_dir: Option<PathBuf>,
    },
    /// Remove only known cached maps and partial downloads.
    ClearAssets {
        #[arg(long)]
        assets_dir: Option<PathBuf>,
        #[arg(long, default_value = "all")]
        map_size: String,
        #[arg(long,default_value="auto",value_parser=["auto","4","16","64"])]
        elevation_size: String,
    },
    /// Show or change settings shared with the Python package.
    Config {
        #[arg(long)]
        assets_dir: Option<PathBuf>,
        #[arg(long, conflicts_with = "assets_dir")]
        reset: bool,
    },
}

#[derive(Parser)]
#[command(
    version,
    about = "Render the Moon locally using the bundled NASA maps.",
    args_conflicts_with_subcommands = true
)]
struct Cli {
    #[command(subcommand)]
    command: Option<Command>,
    /// ISO date (noon UTC) or timestamp with seconds. Default: now.
    #[arg(long)]
    date: Option<String>,
    /// Sea-level observer, local zenith up.
    #[arg(long,num_args=2,allow_negative_numbers=true,value_names=["LAT","LON"])]
    location: Option<Vec<f64>>,
    /// Replay validated JSON instead of computing a new state.
    #[arg(long,conflicts_with_all=["date","location"])]
    state: Option<PathBuf>,
    #[arg(long,default_value_t=512,value_parser=clap::value_parser!(u32).range(4..=65536))]
    width: u32,
    #[arg(long,default_value_t=true,action=clap::ArgAction::Set)]
    transparent_background: bool,
    #[arg(long)]
    output: Option<PathBuf>,
    #[arg(long)]
    state_output: Option<PathBuf>,
    /// Print JSON without opening maps.
    #[arg(long,conflicts_with_all=["output","temporary_maps"])]
    state_only: bool,
    #[command(flatten)]
    maps: MapOptions,
    #[arg(long)]
    offline: bool,
    #[arg(long,conflicts_with_all=["assets_dir","offline"])]
    temporary_maps: bool,
    #[arg(long, value_parser = ["rust"], hide = true)]
    backend: Option<String>,
    #[arg(long)]
    quiet: bool,
}

fn manage(command: Command) -> Result<()> {
    match command {
        Command::Scene(options) => options.run(),
        Command::SetupAssets { maps, force, quiet } => {
            let assets = cache::profile(&maps.map_size.to_lowercase(), &maps.elevation_size)?;
            let dir = cache::directory(maps.assets_dir.as_deref())?;
            cache::setup(&dir, assets, force, quiet)?;
            if !quiet {
                eprintln!("Maps: {}", dir.display());
            }
            Ok(())
        }
        Command::AssetsInfo { assets_dir } => {
            let info = cache::info(&cache::directory(assets_dir.as_deref())?)?;
            println!("{}", serde_json::to_string_pretty(&info)?);
            Ok(())
        }
        Command::ClearAssets {
            assets_dir,
            map_size,
            elevation_size,
        } => {
            let dir = cache::directory(assets_dir.as_deref())?;
            let removed = cache::clear(&dir, &map_size.to_lowercase(), &elevation_size)?;
            println!("Removed {removed} bytes from {}", dir.display());
            Ok(())
        }
        Command::Config { assets_dir, reset } => Settings::configure(assets_dir, reset),
    }
}

/// Parse and execute without exiting the host process (also used by Python).
pub fn cli(args: impl IntoIterator<Item = impl Into<OsString> + Clone>) -> u8 {
    match Cli::try_parse_from(args) {
        Ok(args) => match run(args) {
            Ok(()) => 0,
            Err(error) => {
                eprintln!("Error: {error:#}");
                1
            }
        },
        Err(error) => {
            let _ = error.print();
            error.exit_code() as u8
        }
    }
}

fn run(mut args: Cli) -> Result<()> {
    if let Some(command) = args.command {
        return manage(command);
    }
    args.maps.map_size.make_ascii_lowercase();
    let (state, json) = if let Some(path) = &args.state {
        // Retain application-specific fields and original numeric precision on replay.
        let json = fs::read_to_string(expand(path)?)?;
        let saved: State = serde_json::from_str(&json)?;
        saved.validate()?;
        (saved, json)
    } else {
        let location = args.location.as_ref().map(|v| [v[0], v[1]]);
        let state = calculate_state(args.date.as_deref(), location)?;
        let json = serde_json::to_string_pretty(&state)? + "\n";
        (state, json)
    };
    if args.state_only {
        if let Some(path) = &args.state_output {
            atomic_write(&expand(path)?, json.as_bytes())?;
        }
        print!("{json}");
        return Ok(());
    }

    let disk = Disk {
        width: args.width,
        transparent_background: args.transparent_background,
        map_size: args.maps.map_size,
        elevation_size: args.maps.elevation_size,
        temporary_maps: args.temporary_maps,
        offline: args.offline,
    };
    let output = disk.output(&state, args.output.as_deref(), args.state_output.as_deref())?;
    let input = args.state.as_deref().map(destination).transpose()?;
    ensure!(
        input.as_ref() != Some(&output.image),
        "PNG would overwrite input state"
    );
    let sidecar = (input.as_ref() != Some(&output.state)).then_some(json.as_str());
    disk.save(
        &output,
        &state,
        sidecar,
        args.maps.assets_dir.as_deref(),
        args.quiet,
    )
}

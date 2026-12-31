fn main() -> std::process::ExitCode {
    moon_phase_render::cli(std::env::args_os()).into()
}

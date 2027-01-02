//! Rust CLI entrypoint for VSL core workspace (`compile`, `check`, `parse`).

use std::env;
use std::fs;
use std::process;
use vsl_syntax::parse_source;
use vsl_vir::{compile_summary, to_vir_json};

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 3 {
        eprintln!("Usage: vsl-cli <compile|check|parse> <file.vsl>");
        process::exit(2);
    }
    let cmd = args[1].as_str();
    let path = &args[2];
    let src = fs::read_to_string(path).unwrap_or_else(|e| {
        eprintln!("Error reading {}: {}", path, e);
        process::exit(1);
    });

    match cmd {
        "compile" => match compile_summary(&src) {
            Ok(sum) => println!("{}", to_vir_json(&sum)),
            Err(err) => {
                eprintln!("Compile error: {}", err);
                process::exit(1);
            }
        },
        "check" => match compile_summary(&src) {
            Ok(sum) => println!(
                "OK: {} ({} scenes, {} frames @ {}/{})",
                sum.project_id, sum.scene_count, sum.frame_count, sum.fps.num, sum.fps.den
            ),
            Err(err) => {
                eprintln!("Check failed: {}", err);
                process::exit(1);
            }
        },
        "parse" => match parse_source(&src) {
            Ok(m) => println!("OK: parsed {} top-level node(s), version={:?}", m.nodes.len(), m.version),
            Err(err) => {
                eprintln!("Parse error: {}", err);
                process::exit(1);
            }
        },
        _ => {
            eprintln!("Unknown command '{}'. Usage: vsl-cli <compile|check|parse> <file.vsl>", cmd);
            process::exit(2);
        }
    }
}

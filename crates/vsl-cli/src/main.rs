//! Minimal Rust CLI entrypoint for VSL core workspace.

use std::env;
use std::fs;
use std::process;
use vsl_vir::{compile_summary, to_vir_json};

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 3 || args[1] != "compile" {
        eprintln!("Usage: vsl-cli compile <file.vsl>");
        process::exit(2);
    }
    let src = fs::read_to_string(&args[2]).unwrap_or_else(|e| {
        eprintln!("Error reading {}: {}", args[2], e);
        process::exit(1);
    });
    match compile_summary(&src) {
        Ok(sum) => println!("{}", to_vir_json(&sum)),
        Err(err) => {
            eprintln!("Compile error: {}", err);
            process::exit(1);
        }
    }
}

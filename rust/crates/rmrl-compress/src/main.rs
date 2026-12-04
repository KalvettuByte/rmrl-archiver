use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::Mutex;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::time::Instant;

use clap::Parser;
use rayon::prelude::*;
use rmrl_pdf::{optimize_pdf_lossless, save_bytes_atomic, save_json_atomic};
use serde::{Deserialize, Serialize};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[derive(Parser, Debug)]
#[command(
    name = "rmrl-compress",
    about = "RMRL Zero-Data-Loss Parallel PDF Optimizer (never deletes source PDFs)"
)]
struct Args {
    #[arg(short = 'i', long, default_value = "books", help = "Source directory containing raw PDFs (read-only)")]
    input_dir: PathBuf,
    #[arg(short = 'o', long, default_value = "optimized", help = "Output directory for optimized PDFs")]
    output_dir: PathBuf,
    #[arg(short = 's', long, default_value = "optimization_state.json", help = "State JSON file")]
    state_file: PathBuf,
    #[arg(short = 'w', long, default_value_t = 0, help = "Rayon worker threads (0 = auto)")]
    workers: usize,
    #[arg(long, help = "Audit candidate files without writing output files")]
    dry_run: bool,
    #[arg(long, help = "Optional path to python.exe (with pikepdf) for Fast-Web-View linearization of output PDFs")]
    linearize_py: Option<PathBuf>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct OptEntry {
    orig_size: u64,
    new_size: u64,
    saved: u64,
    kept_original: bool,
}

#[derive(Debug, Default, Clone, Serialize, Deserialize)]
struct OptimizationState {
    completed_files: BTreeMap<String, OptEntry>,
    total_orig_bytes: u64,
    total_new_bytes: u64,
}

fn load_state(path: &Path) -> OptimizationState {
    if let Ok(bytes) = std::fs::read(path)
        && let Ok(st) = serde_json::from_slice::<OptimizationState>(&bytes)
    {
        return st;
    }
    OptimizationState::default()
}

fn collect_input_pdfs(input_dir: &Path, output_dir: &Path) -> Result<Vec<PathBuf>, String> {
    let entries = std::fs::read_dir(input_dir)
        .map_err(|e| format!("failed reading input_dir {}: {e}", input_dir.display()))?;
    let mut files = Vec::new();
    for entry in entries.flatten() {
        let p = entry.path();
        let Some(name) = p.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if !name.ends_with(".pdf") || name.starts_with(".tmp_") {
            continue;
        }
        let out_p = output_dir.join(name);
        if out_p.exists()
            && let Ok(md) = std::fs::metadata(&out_p)
            && md.len() > 1000
        {
            continue;
        }
        if let Ok(md) = entry.metadata()
            && md.is_file()
        {
            files.push((p, md.len()));
        }
    }
    files.sort_by_key(|(_, sz)| *sz);
    Ok(files.into_iter().map(|(p, _)| p).collect())
}

fn optional_linearize_via_python(py_exe: &Path, pdf_path: &Path, expected_pages: usize) -> Result<(), String> {
    let script = r#"
import sys, pikepdf
p = sys.argv[1]
exp_pages = int(sys.argv[2])
tmp = p + ".lin.tmp"
with pikepdf.open(p) as pdf:
    if len(pdf.pages) != exp_pages:
        raise RuntimeError("page count mismatch before linearize")
    pdf.save(tmp, compress_streams=True, linearize=True, object_stream_mode=pikepdf.ObjectStreamMode.generate)
with pikepdf.open(tmp) as chk:
    if len(chk.pages) != exp_pages or not chk.is_linearized:
        raise RuntimeError("linearization verification failed")
import os
os.replace(tmp, p)
"#;
    let mut cmd = Command::new(py_exe);
    cmd.arg("-c")
        .arg(script)
        .arg(pdf_path)
        .arg(expected_pages.to_string());
    #[cfg(windows)]
    {
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    let out = cmd.output().map_err(|e| format!("failed spawning python: {e}"))?;
    if !out.status.success() {
        let _ = std::fs::remove_file(format!("{}.lin.tmp", pdf_path.display()));
        return Err(String::from_utf8_lossy(&out.stderr).trim().to_string());
    }
    Ok(())
}

fn main() {
    let args = Args::parse();
    if args.input_dir == args.output_dir {
        eprintln!("Safety error: --input-dir and --output-dir must be distinct so originals are never overwritten.");
        std::process::exit(1);
    }
    if !args.dry_run
        && let Err(e) = std::fs::create_dir_all(&args.output_dir)
    {
        eprintln!("Failed to create output directory {}: {e}", args.output_dir.display());
        std::process::exit(1);
    }

    if args.workers > 0 {
        let _ = rayon::ThreadPoolBuilder::new()
            .num_threads(args.workers)
            .build_global();
    }

    let pending = match collect_input_pdfs(&args.input_dir, &args.output_dir) {
        Ok(list) => list,
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(1);
        }
    };

    println!("==========================================================================================");
    println!("  RMRL RUST ZERO-LOSS PARALLEL OPTIMIZER (SOURCE FILES READ-ONLY / NEVER DELETED)");
    println!(
        "  Input: {} | Output: {} | Pending: {} | Mode: {}",
        args.input_dir.display(),
        args.output_dir.display(),
        pending.len(),
        if args.dry_run { "DRY-RUN" } else { "OPTIMIZE" }
    );
    println!("==========================================================================================");

    if pending.is_empty() {
        println!("No pending PDFs to optimize.");
        return;
    }

    let state = Mutex::new(load_state(&args.state_file));
    let shutdown = AtomicBool::new(false);
    let processed_cnt = AtomicUsize::new(0);
    let err_cnt = AtomicUsize::new(0);
    let t0 = Instant::now();

    pending.par_iter().for_each(|src_path| {
        if shutdown.load(Ordering::Relaxed) {
            return;
        }
        let name = src_path
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("book.pdf")
            .to_string();

        let raw = match std::fs::read(src_path) {
            Ok(b) => b,
            Err(e) => {
                eprintln!("  [ERR] Failed reading {}: {e}", src_path.display());
                err_cnt.fetch_add(1, Ordering::Relaxed);
                return;
            }
        };

        let report = match optimize_pdf_lossless(&raw, args.dry_run) {
            Ok(r) => r,
            Err(e) => {
                eprintln!("  [ERR] Failed optimizing {}: {e}", name);
                err_cnt.fetch_add(1, Ordering::Relaxed);
                return;
            }
        };

        if !args.dry_run {
            let dst_path = args.output_dir.join(&name);
            if let Err(e) = save_bytes_atomic(&dst_path, &report.output_bytes) {
                eprintln!("  [ERR] Failed writing {}: {e}", dst_path.display());
                err_cnt.fetch_add(1, Ordering::Relaxed);
                return;
            }
            if let Some(ref py_exe) = args.linearize_py
                && let Err(e) = optional_linearize_via_python(py_exe, &dst_path, report.pages_processed)
            {
                eprintln!("  [WARN] Optional linearization skipped for {}: {e}", name);
            }
        }

        let final_size = if !args.dry_run {
            std::fs::metadata(args.output_dir.join(&name))
                .map(|m| m.len())
                .unwrap_or(report.new_size as u64)
        } else {
            report.new_size as u64
        };
        let orig_u64 = report.orig_size as u64;
        let saved_u64 = orig_u64.saturating_sub(final_size);
        let pct = if orig_u64 > 0 {
            (saved_u64 as f64 / orig_u64 as f64) * 100.0
        } else {
            0.0
        };

        println!(
            "  [OK] {} | {:.2} MB -> {:.2} MB ({:.1}% saved) | imgs {}/{} | {}",
            name,
            (orig_u64 as f64) / (1024.0 * 1024.0),
            (final_size as f64) / (1024.0 * 1024.0),
            pct,
            report.images_optimized,
            report.images_checked,
            if report.kept_original { "RAW_KEPT" } else { "OPTIMIZED" }
        );

        if !args.dry_run {
            let mut st = state.lock().unwrap();
            st.completed_files.insert(
                name,
                OptEntry {
                    orig_size: orig_u64,
                    new_size: final_size,
                    saved: saved_u64,
                    kept_original: report.kept_original,
                },
            );
            st.total_orig_bytes = st.completed_files.values().map(|v| v.orig_size).sum();
            st.total_new_bytes = st.completed_files.values().map(|v| v.new_size).sum();
            if let Err(e) = save_json_atomic(&args.state_file, &*st) {
                eprintln!("  [WARN] Failed saving state: {e}");
            }
        }
        processed_cnt.fetch_add(1, Ordering::Relaxed);
    });

    let st = state.lock().unwrap();
    let total_saved = st.total_orig_bytes.saturating_sub(st.total_new_bytes);
    println!(
        "\nFinished {} files ({} errors) in {:.1}s | Total saved: {:.2} MB",
        processed_cnt.load(Ordering::Relaxed),
        err_cnt.load(Ordering::Relaxed),
        t0.elapsed().as_secs_f64(),
        (total_saved as f64) / (1024.0 * 1024.0)
    );
}

//! codemind-server: read-only local API + static UI for one analysed project.
//!
//! Launched by `codemind start`. Binds 127.0.0.1 only (there is deliberately
//! no option to change the interface), prints `CODEMIND_LISTENING <addr>` on
//! stdout once ready, and stops on Ctrl-C or when stdin closes.

mod api;
mod engine;
mod graph;
mod source;

use std::io::{Read, Write};
use std::net::{Ipv4Addr, SocketAddr};
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::Arc;

use clap::Parser;

#[derive(Parser)]
#[command(name = "codemind-server", version, about = "Read-only local CodeMind workspace server")]
struct Args {
    /// Graph JSON produced by `codemind analyze`.
    #[arg(long)]
    graph: PathBuf,
    /// Project root the graph was built from (the only directory served).
    #[arg(long)]
    root: PathBuf,
    /// Port on 127.0.0.1; 0 picks a free port.
    #[arg(long, default_value_t = 0)]
    port: u16,
    /// Directory with the built frontend (index.html).
    #[arg(long)]
    static_dir: Option<PathBuf>,
    /// Shut down when stdin reaches EOF (set by `codemind start`).
    #[arg(long)]
    exit_on_stdin_eof: bool,
    /// Python interpreter that runs the context engine worker (Phase 3).
    /// Without it, context routes answer 503 and the rest of the API works.
    #[arg(long)]
    engine_python: Option<PathBuf>,
}

fn fail(msg: String) -> ExitCode {
    eprintln!("codemind-server: error: {msg}");
    ExitCode::from(2)
}

#[tokio::main]
async fn main() -> ExitCode {
    let args = Args::parse();
    let raw = match std::fs::read(&args.graph) {
        Ok(b) => b,
        Err(e) => return fail(format!("cannot read graph {}: {e}", args.graph.display())),
    };
    let graph = match graph::Graph::from_bytes(raw) {
        Ok(g) => g,
        Err(e) => return fail(e),
    };
    let root = match std::fs::canonicalize(&args.root) {
        Ok(r) if r.is_dir() => r,
        Ok(r) => return fail(format!("root is not a directory: {}", r.display())),
        Err(e) => return fail(format!("cannot open root {}: {e}", args.root.display())),
    };

    let listener = match tokio::net::TcpListener::bind(SocketAddr::from((Ipv4Addr::LOCALHOST, args.port))).await {
        Ok(l) => l,
        Err(e) => return fail(format!("cannot bind 127.0.0.1:{}: {e}", args.port)),
    };
    let addr = match listener.local_addr() {
        Ok(a) => a,
        Err(e) => return fail(format!("cannot read bound address: {e}")),
    };
    let engine = match &args.engine_python {
        Some(py) => engine::Engine::start(py, &args.graph),
        None => engine::Engine::disabled("context engine not configured (start the server with --engine-python)"),
    };
    let auth = api::Auth::from_env();
    let state = Arc::new(api::AppState::with_auth(graph, root, addr.port(), engine, auth));
    let app = api::router(state, args.static_dir);

    println!("CODEMIND_LISTENING {addr}");
    let _ = std::io::stdout().flush();

    let (tx, rx) = tokio::sync::oneshot::channel::<()>();
    if args.exit_on_stdin_eof {
        std::thread::spawn(move || {
            let mut sink = [0u8; 256];
            let mut stdin = std::io::stdin();
            while matches!(stdin.read(&mut sink), Ok(n) if n > 0) {}
            let _ = tx.send(());
        });
    } else {
        std::mem::forget(tx);
    }
    let shutdown = async move {
        tokio::select! {
            _ = tokio::signal::ctrl_c() => {},
            _ = rx => {},
        }
    };
    if let Err(e) = axum::serve(listener, app).with_graceful_shutdown(shutdown).await {
        return fail(format!("server error: {e}"));
    }
    ExitCode::SUCCESS
}

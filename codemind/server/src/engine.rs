//! Bridge to the Python context engine (`python -m codemind.core.context.worker`).
//!
//! The engine keeps the language adapters (trace formats, tokens) in Python, so
//! the server forwards context requests to one long-lived worker over
//! newline-delimited JSON, one request at a time. If the worker is missing or
//! dies, context routes answer 503 and the rest of the workspace keeps working.

use std::io::{BufRead, BufReader, Write};
use std::path::Path;
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::Mutex;

use serde_json::{json, Value};

struct Proc {
    child: Child,
    stdin: ChildStdin,
    stdout: BufReader<ChildStdout>,
    next_id: u64,
}

impl Proc {
    fn request(&mut self, op: &str, args: &Value) -> Result<(u16, Value), String> {
        self.next_id += 1;
        let id = self.next_id;
        let line = json!({"id": id, "op": op, "args": args}).to_string();
        self.stdin.write_all(line.as_bytes()).map_err(|e| e.to_string())?;
        self.stdin.write_all(b"\n").map_err(|e| e.to_string())?;
        self.stdin.flush().map_err(|e| e.to_string())?;
        let mut buf = String::new();
        if self.stdout.read_line(&mut buf).map_err(|e| e.to_string())? == 0 {
            return Err("context engine exited".into());
        }
        let resp: Value = serde_json::from_str(&buf).map_err(|e| format!("bad engine response: {e}"))?;
        if resp["id"] != json!(id) {
            return Err("engine response out of order".into());
        }
        let status = resp["status"].as_u64().unwrap_or(500) as u16;
        Ok((status, resp["body"].clone()))
    }
}

impl Drop for Proc {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

pub struct Engine {
    inner: Mutex<Option<Proc>>,
    reason: String,
}

impl Engine {
    pub fn disabled(reason: &str) -> Engine {
        Engine { inner: Mutex::new(None), reason: reason.to_string() }
    }

    /// Spawn the worker and wait for its ready line.
    pub fn start(python: &Path, graph: &Path) -> Engine {
        let spawned = Command::new(python)
            .args(["-m", "codemind.core.context.worker", "--graph"])
            .arg(graph)
            // Secrets stay in the server: the worker authorises by the `_actor` tag the server sets.
            .env_remove("CODEMIND_CONNECT_TOKEN")
            .env_remove("CODEMIND_LOGIN_CODE")
            .env_remove("CODEMIND_UI_SECRET")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .spawn();
        let mut child = match spawned {
            Ok(c) => c,
            Err(e) => return Engine::disabled(&format!("cannot start context engine: {e}")),
        };
        let (Some(stdin), Some(stdout)) = (child.stdin.take(), child.stdout.take()) else {
            let _ = child.kill();
            return Engine::disabled("context engine pipes unavailable");
        };
        let mut stdout = BufReader::new(stdout);
        let mut first = String::new();
        let ready = stdout.read_line(&mut first).ok().filter(|&n| n > 0).and_then(|_| serde_json::from_str::<Value>(&first).ok());
        if ready.map(|v| v["ready"] == json!(true)) != Some(true) {
            let _ = child.kill();
            let _ = child.wait();
            return Engine::disabled("context engine failed to start (see messages above)");
        }
        Engine { inner: Mutex::new(Some(Proc { child, stdin, stdout, next_id: 0 })), reason: String::new() }
    }

    pub fn available(&self) -> bool {
        self.inner.lock().map(|g| g.is_some()).unwrap_or(false)
    }

    /// Run one engine operation. Blocking: call from `spawn_blocking`.
    pub fn call(&self, op: &str, args: &Value) -> (u16, Value) {
        let mut guard = self.inner.lock().unwrap_or_else(|p| p.into_inner());
        let Some(proc_) = guard.as_mut() else {
            return (503, unavailable(&self.reason));
        };
        match proc_.request(op, args) {
            Ok(r) => r,
            Err(e) => {
                eprintln!("codemind-server: context engine stopped: {e}");
                *guard = None;
                (503, unavailable(&e))
            }
        }
    }
}

fn unavailable(reason: &str) -> Value {
    let msg = if reason.is_empty() { "context engine is not running".to_string() } else { reason.to_string() };
    json!({"error": {"code": "engine_unavailable", "message": msg}})
}

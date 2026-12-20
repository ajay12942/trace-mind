//! HTTP routes. The project is never modified: GET/HEAD for reads, POST only to carry
//! a JSON query (Phase 3 context routes) or an agent / Inspector request (Phase 4).
//!
//! Phase 4 credentials:
//! * connect token (bearer, from the per-user run file): may only open agent sessions,
//!   refresh the graph and import usage from the CLI;
//! * session token (bearer, issued by the worker): agent tool calls;
//! * UI cookie (`cm_ui`, set once via the one-time `/auth?code=` link): Inspector routes.
//!
//! Agent routes refuse any request carrying an `Origin` header (browsers always send it on
//! POST); UI routes refuse any request carrying `Authorization`. The server tags every worker
//! request with the credential it checked (`_actor`).

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, RwLock};

use axum::body::Bytes;
use axum::extract::rejection::BytesRejection;
use axum::extract::{DefaultBodyLimit, Path, Query, Request, State};
use axum::http::{header, HeaderMap, HeaderValue, Method, StatusCode};
use axum::middleware::{self, Next};
use axum::response::{Html, IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use serde_json::{json, Value};
use tower_http::services::{ServeDir, ServeFile};

use crate::engine::Engine;
use crate::graph::Graph;
use crate::source::{self, SourceError};

pub const MAX_DEPTH: usize = 5;
pub const UI_COOKIE: &str = "cm_ui";

/// The served graph and its file-level aggregation; replaced as a whole on refresh.
pub struct GraphView {
    pub graph: Graph,
    pub file_edges: Value,
}

impl GraphView {
    pub fn new(graph: Graph) -> GraphView {
        let agg = graph.file_level();
        let file_edges = json!({ "edges": agg.edges, "totals": agg.totals() });
        GraphView { graph, file_edges }
    }
}

/// Secrets handed over by `codemind start` (environment, never argv). All optional:
/// without them the agent and Inspector routes are disabled and Phase 2/3 work as before.
#[derive(Default)]
pub struct Auth {
    pub connect_token: Option<String>,
    pub login_code: Mutex<Option<String>>,
    pub ui_secret: Option<String>,
}

impl Auth {
    pub fn from_env() -> Auth {
        let get = |k: &str| std::env::var(k).ok().filter(|v| v.len() >= 16);
        Auth {
            connect_token: get("CODEMIND_CONNECT_TOKEN"),
            login_code: Mutex::new(get("CODEMIND_LOGIN_CODE")),
            ui_secret: get("CODEMIND_UI_SECRET"),
        }
    }
}

pub struct AppState {
    view: RwLock<Arc<GraphView>>,
    pub graph_version: AtomicU64,
    pub root: PathBuf,
    pub allowed_hosts: Vec<String>,
    pub engine: Engine,
    pub auth: Auth,
}

impl AppState {
    pub fn with_auth(graph: Graph, root: PathBuf, port: u16, engine: Engine, auth: Auth) -> AppState {
        AppState {
            view: RwLock::new(Arc::new(GraphView::new(graph))),
            graph_version: AtomicU64::new(1),
            root,
            allowed_hosts: vec![format!("127.0.0.1:{port}"), format!("localhost:{port}")],
            engine,
            auth,
        }
    }

    pub fn view(&self) -> Arc<GraphView> {
        self.view.read().unwrap_or_else(|p| p.into_inner()).clone()
    }

    /// Swap in a re-analysed graph written by the worker (refresh).
    pub fn reload(&self, path: &str) -> Result<(), String> {
        let raw = std::fs::read(path).map_err(|e| format!("cannot read refreshed graph {path}: {e}"))?;
        let graph = Graph::from_bytes(raw)?;
        let view = Arc::new(GraphView::new(graph));
        *self.view.write().unwrap_or_else(|p| p.into_inner()) = view;
        self.graph_version.fetch_add(1, Ordering::SeqCst);
        Ok(())
    }
}

/// Phase 3 context routes that take a JSON body.
const POST_ROUTES: &[&str] = &["/api/error", "/api/slice", "/api/readiness"];
/// Phase 4 agent routes (bearer token, never from a browser).
const AGENT_ROUTES: &[&str] = &["/api/agent/sessions", "/api/agent/call", "/api/agent/close", "/api/agent/refresh",
    "/api/agent/usage"];
pub const MAX_BODY_BYTES: usize = 256 * 1024;
/// Usage reports (transcripts) can be large.
pub const MAX_USAGE_BYTES: usize = 64 * 1024 * 1024;

pub struct ApiError(StatusCode, &'static str, String);

impl ApiError {
    fn bad(msg: impl Into<String>) -> Self {
        ApiError(StatusCode::BAD_REQUEST, "bad_request", msg.into())
    }
    fn not_found(msg: impl Into<String>) -> Self {
        ApiError(StatusCode::NOT_FOUND, "not_found", msg.into())
    }
    fn unauthorized(code: &'static str, msg: impl Into<String>) -> Self {
        ApiError(StatusCode::UNAUTHORIZED, code, msg.into())
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        (self.0, Json(json!({"error": {"code": self.1, "message": self.2}}))).into_response()
    }
}

impl From<SourceError> for ApiError {
    fn from(e: SourceError) -> Self {
        match e {
            SourceError::BadRequest(m) => ApiError(StatusCode::BAD_REQUEST, "bad_request", m),
            SourceError::Forbidden(m) => ApiError(StatusCode::FORBIDDEN, "forbidden", m),
            SourceError::NotFound(m) => ApiError(StatusCode::NOT_FOUND, "not_found", m),
            SourceError::TooLarge(m) => ApiError(StatusCode::PAYLOAD_TOO_LARGE, "too_large", m),
            SourceError::Unsupported(m) => ApiError(StatusCode::UNSUPPORTED_MEDIA_TYPE, "not_text", m),
        }
    }
}

type Shared = State<Arc<AppState>>;
type Params = Query<HashMap<String, String>>;

fn parse_usize(q: &HashMap<String, String>, key: &str) -> Result<Option<usize>, ApiError> {
    match q.get(key) {
        None => Ok(None),
        Some(v) => v.parse::<usize>().map(Some).map_err(|_| ApiError::bad(format!("'{key}' must be a non-negative integer"))),
    }
}

async fn health(State(st): Shared) -> Json<Value> {
    let v = st.view();
    Json(json!({
        "status": "ok",
        "schema_version": v.graph.doc.schema_version,
        "project": v.graph.doc.project,
        "counts": v.graph.counts(),
        "context_engine": st.engine.available(),
        "graph_version": st.graph_version.load(Ordering::SeqCst),
        "agent_routes": st.auth.connect_token.is_some(),
    }))
}

async fn graph(State(st): Shared, Query(q): Params) -> Result<Response, ApiError> {
    let v = st.view();
    let (file, node) = (q.get("file"), q.get("node"));
    if file.is_some() && node.is_some() {
        return Err(ApiError::bad("give either 'file' or 'node', not both"));
    }
    if let Some(path) = file {
        let doc = v.graph.file_subgraph(path).ok_or_else(|| ApiError::not_found(format!("no file in graph: {path}")))?;
        return Ok(Json(doc).into_response());
    }
    if let Some(id) = node {
        let depth = parse_usize(&q, "depth")?.unwrap_or(1);
        if depth > MAX_DEPTH {
            return Err(ApiError::bad(format!("'depth' must be between 0 and {MAX_DEPTH}")));
        }
        let doc = v.graph.node_subgraph(id, depth).ok_or_else(|| ApiError::not_found(format!("no node: {id}")))?;
        return Ok(Json(doc).into_response());
    }
    if q.contains_key("depth") {
        return Err(ApiError::bad("'depth' requires 'node'"));
    }
    Ok(([(header::CONTENT_TYPE, "application/json")], v.graph.raw.clone()).into_response())
}

async fn node(State(st): Shared, Path(id): Path<String>) -> Result<Json<Value>, ApiError> {
    st.view().graph.node_details(&id).map(Json).ok_or_else(|| ApiError::not_found(format!("no node: {id}")))
}

async fn file_edges(State(st): Shared) -> Json<Value> {
    Json(st.view().file_edges.clone())
}

async fn file_edge_pair(State(st): Shared, Path((from, to)): Path<(String, String)>) -> Result<Json<Value>, ApiError> {
    let v = st.view();
    for id in [&from, &to] {
        if v.graph.node(id).map(|n| n.kind != "file").unwrap_or(true) {
            return Err(ApiError::not_found(format!("not a file node: {id}")));
        }
    }
    let edges: Vec<Value> = v.file_edges["edges"]
        .as_array()
        .map(|a| a.iter().filter(|e| e["from"] == from.as_str() && e["to"] == to.as_str()).cloned().collect())
        .unwrap_or_default();
    Ok(Json(json!({"from": from, "to": to, "edges": edges})))
}

fn normalise_rel(path: &str) -> String {
    path.replace('\\', "/").split('/').filter(|s| !s.is_empty() && *s != ".").collect::<Vec<_>>().join("/")
}

// ------------------------------------------------------------------ context engine (Phase 3)

async fn engine_value(st: Arc<AppState>, op: &'static str, args: Value) -> (u16, Value) {
    let res = tokio::task::spawn_blocking(move || st.engine.call(op, &args)).await;
    res.unwrap_or_else(|_| (500, json!({"error": {"code": "internal", "message": "context engine task failed"}})))
}

fn respond(status: u16, body: Value) -> Response {
    (StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR), Json(body)).into_response()
}

async fn engine_call(st: Arc<AppState>, op: &'static str, args: Value) -> Response {
    let (status, body) = engine_value(st, op, args).await;
    respond(status, body)
}

fn json_body(body: &Result<Bytes, BytesRejection>) -> Result<Value, ApiError> {
    let body = match body {
        Ok(b) => b,
        Err(e) if e.status() == StatusCode::PAYLOAD_TOO_LARGE => {
            return Err(ApiError(StatusCode::PAYLOAD_TOO_LARGE, "too_large", format!("request body is larger than {MAX_BODY_BYTES} bytes")))
        }
        Err(e) => return Err(ApiError::bad(format!("cannot read request body: {e}"))),
    };
    let v: Value = serde_json::from_slice(body).map_err(|e| ApiError::bad(format!("request body is not valid JSON: {e}")))?;
    if !v.is_object() {
        return Err(ApiError::bad("request body must be a JSON object"));
    }
    Ok(v)
}

async fn post_error(State(st): Shared, body: Result<Bytes, BytesRejection>) -> Result<Response, ApiError> {
    Ok(engine_call(st, "error", strip_actor(json_body(&body)?)).await)
}

async fn post_slice(State(st): Shared, body: Result<Bytes, BytesRejection>) -> Result<Response, ApiError> {
    Ok(engine_call(st, "slice", strip_actor(json_body(&body)?)).await)
}

async fn post_readiness(State(st): Shared, body: Result<Bytes, BytesRejection>) -> Result<Response, ApiError> {
    Ok(engine_call(st, "readiness", strip_actor(json_body(&body)?)).await)
}

fn strip_actor(mut v: Value) -> Value {
    if let Some(o) = v.as_object_mut() {
        o.remove("_actor");
    }
    v
}

fn node_args(id: String, q: &HashMap<String, String>) -> Value {
    json!({"node": id, "session": q.get("session")})
}

async fn get_function(State(st): Shared, Path(id): Path<String>, Query(q): Params) -> Response {
    engine_call(st, "function", node_args(id, &q)).await
}

async fn get_callers(State(st): Shared, Path(id): Path<String>, Query(q): Params) -> Response {
    engine_call(st, "callers", node_args(id, &q)).await
}

async fn get_callees(State(st): Shared, Path(id): Path<String>, Query(q): Params) -> Response {
    engine_call(st, "callees", node_args(id, &q)).await
}

async fn get_related(State(st): Shared, Path(id): Path<String>, Query(q): Params) -> Response {
    engine_call(st, "related", node_args(id, &q)).await
}

async fn get_session(State(st): Shared, Path(id): Path<String>) -> Response {
    engine_call(st, "session", json!({"session": id})).await
}

async fn source_text(State(st): Shared, Query(q): Params) -> Result<Response, ApiError> {
    let rel = q.get("path").map(String::as_str).unwrap_or("");
    let (start, end) = (parse_usize(&q, "start")?, parse_usize(&q, "end")?);
    if let Some(session) = q.get("session") {
        // Logged retrieval: the engine reads the file with the same root rules and records it.
        let lang = {
            let v = st.view();
            v.graph.file_by_path.get(&normalise_rel(rel)).map(|&i| v.graph.doc.nodes[i].language.clone())
        };
        let resp = engine_call(st, "file", json!({"path": rel, "start": start, "end": end, "session": session})).await;
        if resp.status() != StatusCode::OK {
            return Ok(resp);
        }
        let bytes = axum::body::to_bytes(resp.into_body(), 4 * 1024 * 1024 + MAX_BODY_BYTES)
            .await
            .map_err(|_| ApiError::bad("engine response too large"))?;
        let mut v: Value = serde_json::from_slice(&bytes).unwrap_or_default();
        v["language"] = json!(lang);
        return Ok(Json(v).into_response());
    }
    Ok(source_text_direct(st, rel, start, end)?.into_response())
}

fn source_text_direct(st: Arc<AppState>, rel: &str, start: Option<usize>, end: Option<usize>) -> Result<Json<Value>, ApiError> {
    let abs = source::resolve(&st.root, rel)?;
    let text = source::read_text(&abs, &normalise_rel(rel), start, end)?;
    let v = st.view();
    let language = v.graph.file_by_path.get(&text.path).map(|&i| v.graph.doc.nodes[i].language.clone());
    let mut out = serde_json::to_value(text).unwrap_or_default();
    out["language"] = json!(language);
    Ok(Json(out))
}

async fn files(State(st): Shared) -> Json<Value> {
    let (list, truncated) = source::list_files(&st.root);
    let v = st.view();
    let entries: Vec<Value> = list
        .into_iter()
        .map(|f| {
            let node = v.graph.file_by_path.get(&f.path).map(|&i| &v.graph.doc.nodes[i]);
            json!({
                "path": f.path, "size": f.size,
                "in_graph": node.is_some(),
                "node_id": node.map(|n| n.id.clone()),
                "language": node.map(|n| n.language.clone()),
            })
        })
        .collect();
    Json(json!({"files": entries, "truncated": truncated}))
}

// ------------------------------------------------------------------ Phase 4: auth helpers

/// Constant-time comparison for secrets.
fn ct_eq(a: &str, b: &str) -> bool {
    let (a, b) = (a.as_bytes(), b.as_bytes());
    if a.len() != b.len() {
        return false;
    }
    a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

fn bearer(headers: &HeaderMap) -> Option<String> {
    let v = headers.get(header::AUTHORIZATION)?.to_str().ok()?;
    let t = v.strip_prefix("Bearer ").or_else(|| v.strip_prefix("bearer "))?.trim();
    (!t.is_empty()).then(|| t.to_string())
}

fn cookie(headers: &HeaderMap, name: &str) -> Option<String> {
    for v in headers.get_all(header::COOKIE) {
        let Ok(s) = v.to_str() else { continue };
        for part in s.split(';') {
            if let Some((k, val)) = part.trim().split_once('=') {
                if k == name {
                    return Some(val.to_string());
                }
            }
        }
    }
    None
}

fn require_connect(st: &AppState, headers: &HeaderMap) -> Result<(), ApiError> {
    let Some(expected) = &st.auth.connect_token else {
        return Err(ApiError(StatusCode::SERVICE_UNAVAILABLE, "agent_disabled",
            "agent routes are disabled: start the workspace with `codemind start`".into()));
    };
    match bearer(headers) {
        Some(t) if ct_eq(&t, expected) => Ok(()),
        Some(_) => Err(ApiError::unauthorized("invalid_token", "invalid connect token")),
        None => Err(ApiError::unauthorized("missing_token", "missing bearer token")),
    }
}

fn ui_authenticated(st: &AppState, headers: &HeaderMap) -> bool {
    match (&st.auth.ui_secret, cookie(headers, UI_COOKIE)) {
        (Some(secret), Some(c)) => headers.get(header::AUTHORIZATION).is_none() && ct_eq(&c, secret),
        _ => false,
    }
}

fn require_ui(st: &AppState, headers: &HeaderMap) -> Result<(), ApiError> {
    if headers.get(header::AUTHORIZATION).is_some() {
        return Err(ApiError(StatusCode::FORBIDDEN, "forbidden", "Inspector routes do not accept Authorization".into()));
    }
    if ui_authenticated(st, headers) {
        Ok(())
    } else {
        Err(ApiError::unauthorized("not_logged_in",
            "open the workspace through the one-time link printed by `codemind start`"))
    }
}

fn with_actor(mut v: Value, actor: &str) -> Value {
    if !v.is_object() {
        v = json!({});
    }
    v["_actor"] = json!(actor);
    v
}

/// Forward to the worker; if it re-analysed the project, swap in the new graph first.
async fn forward_with_reload(st: Arc<AppState>, op: &'static str, args: Value) -> Response {
    let (status, mut body) = engine_value(st.clone(), op, args).await;
    if let Some(path) = body.get("graph_path").and_then(|p| p.as_str()).map(str::to_string) {
        if let Err(e) = st.reload(&path) {
            eprintln!("codemind-server: {e}");
            return respond(500, json!({"error": {"code": "internal", "message": e}}));
        }
        if let Some(o) = body.as_object_mut() {
            o.remove("graph_path");
            o.insert("graph_version".into(), json!(st.graph_version.load(Ordering::SeqCst)));
        }
    }
    respond(status, body)
}

// ------------------------------------------------------------------ Phase 4: agent routes

async fn agent_sessions(State(st): Shared, headers: HeaderMap, body: Result<Bytes, BytesRejection>) -> Result<Response, ApiError> {
    require_connect(&st, &headers)?;
    let a = json_body(&body)?;
    Ok(engine_call(st, "agent.open", json!({"_actor": "connect", "client": a.get("client").cloned().unwrap_or(json!({}))})).await)
}

async fn agent_call(State(st): Shared, headers: HeaderMap, body: Result<Bytes, BytesRejection>) -> Result<Response, ApiError> {
    let token = bearer(&headers).ok_or_else(|| ApiError::unauthorized("missing_token", "missing bearer token"))?;
    let a = json_body(&body)?;
    let args = json!({"_actor": "agent", "token": token, "tool": a.get("tool").cloned().unwrap_or(Value::Null),
                      "args": a.get("args").cloned().unwrap_or(json!({}))});
    Ok(forward_with_reload(st, "agent.call", args).await)
}

async fn agent_close(State(st): Shared, headers: HeaderMap) -> Result<Response, ApiError> {
    let token = bearer(&headers).ok_or_else(|| ApiError::unauthorized("missing_token", "missing bearer token"))?;
    Ok(engine_call(st, "agent.close", json!({"_actor": "agent", "token": token})).await)
}

async fn agent_refresh(State(st): Shared, headers: HeaderMap) -> Result<Response, ApiError> {
    require_connect(&st, &headers)?;
    Ok(forward_with_reload(st, "refresh", json!({"_actor": "cli"})).await)
}

async fn agent_usage(State(st): Shared, headers: HeaderMap, body: Result<Bytes, BytesRejection>) -> Result<Response, ApiError> {
    require_connect(&st, &headers)?;
    let a = json_body(&body)?;
    Ok(engine_call(st, "ui.usage", with_actor(a, "cli")).await)
}

// ------------------------------------------------------------------ Phase 4: Inspector (UI) routes

async fn auth_login(State(st): Shared, Query(q): Params) -> Response {
    let given = q.get("code").cloned().unwrap_or_default();
    let ok = {
        let mut slot = st.auth.login_code.lock().unwrap_or_else(|p| p.into_inner());
        match slot.as_deref() {
            Some(code) if ct_eq(code, &given) => {
                *slot = None; // one use only
                true
            }
            _ => false,
        }
    };
    match (ok, &st.auth.ui_secret) {
        (true, Some(secret)) => {
            let set = format!("{UI_COOKIE}={secret}; HttpOnly; SameSite=Strict; Path=/");
            (StatusCode::SEE_OTHER, [(header::LOCATION, "/".to_string()), (header::SET_COOKIE, set)]).into_response()
        }
        _ => (StatusCode::FORBIDDEN, Html(
            "<!doctype html><meta charset=utf-8><title>CodeMind</title><body style=\"font-family:system-ui;margin:3rem\">\
             <h1>Login link not valid</h1><p>This one-time link was already used or is wrong. The workspace is still \
             readable at <a href=\"/\">/</a>; the Agent tab's controls need the link printed by a fresh \
             <code>codemind start</code>.</p></body>")).into_response(),
    }
}

async fn ui_whoami(State(st): Shared, headers: HeaderMap) -> Json<Value> {
    Json(json!({"authenticated": ui_authenticated(&st, &headers), "agent_routes": st.auth.connect_token.is_some()}))
}

async fn ui_sessions(State(st): Shared, headers: HeaderMap) -> Result<Response, ApiError> {
    require_ui(&st, &headers)?;
    Ok(engine_call(st, "ui.sessions", json!({"_actor": "ui"})).await)
}

async fn ui_session(State(st): Shared, headers: HeaderMap, Path(id): Path<String>) -> Result<Response, ApiError> {
    require_ui(&st, &headers)?;
    Ok(engine_call(st, "ui.session", json!({"_actor": "ui", "id": id})).await)
}

async fn ui_result(State(st): Shared, headers: HeaderMap, Path((id, seq)): Path<(String, u64)>) -> Result<Response, ApiError> {
    require_ui(&st, &headers)?;
    Ok(engine_call(st, "ui.result", json!({"_actor": "ui", "id": id, "seq": seq})).await)
}

async fn ui_end(State(st): Shared, headers: HeaderMap, Path(id): Path<String>) -> Result<Response, ApiError> {
    require_ui(&st, &headers)?;
    Ok(engine_call(st, "ui.end", json!({"_actor": "ui", "id": id})).await)
}

async fn ui_usage(State(st): Shared, headers: HeaderMap, Path(id): Path<String>, body: Result<Bytes, BytesRejection>) -> Result<Response, ApiError> {
    require_ui(&st, &headers)?;
    let mut a = json_body(&body)?;
    a["id"] = json!(id);
    Ok(engine_call(st, "ui.usage", with_actor(a, "ui")).await)
}

async fn ui_refresh(State(st): Shared, headers: HeaderMap) -> Result<Response, ApiError> {
    require_ui(&st, &headers)?;
    Ok(forward_with_reload(st, "refresh", json!({"_actor": "ui"})).await)
}

async fn api_not_found(req: Request) -> ApiError {
    ApiError::not_found(format!("no such endpoint: {}", req.uri().path()))
}

fn json_ctype_ok(req: &Request) -> bool {
    let ctype = req.headers().get(header::CONTENT_TYPE).and_then(|h| h.to_str().ok()).unwrap_or("");
    ctype.trim_start().to_ascii_lowercase().starts_with("application/json")
}

/// Reject other hosts (DNS-rebinding defence) and any method a route does not allow.
async fn guard(State(st): Shared, req: Request, next: Next) -> Response {
    let host = req.headers().get(header::HOST).and_then(|h| h.to_str().ok()).unwrap_or("");
    if !st.allowed_hosts.iter().any(|h| h == host) {
        return ApiError(StatusCode::FORBIDDEN, "bad_host", format!("host '{host}' is not allowed")).into_response();
    }
    let path = req.uri().path().to_string();
    let origin = req.headers().get(header::ORIGIN).and_then(|h| h.to_str().ok()).map(str::to_string);
    let origin_ok = |o: &str| st.allowed_hosts.iter().any(|h| o == format!("http://{h}"));
    let is_agent = AGENT_ROUTES.contains(&path.as_str());
    let is_ui = path.starts_with("/api/ui/");
    if is_agent {
        // Never from a browser: every browser POST carries Origin.
        if origin.is_some() {
            return ApiError(StatusCode::FORBIDDEN, "origin_not_allowed", "agent routes do not accept browser requests".into())
                .into_response();
        }
        if req.method() != Method::POST {
            return ApiError(StatusCode::METHOD_NOT_ALLOWED, "method_not_allowed", "use POST".into()).into_response();
        }
        if !json_ctype_ok(&req) {
            return ApiError(StatusCode::UNSUPPORTED_MEDIA_TYPE, "bad_content_type", "send the body as application/json".into())
                .into_response();
        }
    } else if req.method() == Method::POST && (POST_ROUTES.contains(&path.as_str()) || is_ui) {
        // A JSON content type forces a CORS preflight from any other origin (never granted).
        if !json_ctype_ok(&req) {
            return ApiError(StatusCode::UNSUPPORTED_MEDIA_TYPE, "bad_content_type", "send the body as application/json".into())
                .into_response();
        }
        match (&origin, is_ui) {
            (Some(o), _) if !origin_ok(o) => {
                return ApiError(StatusCode::FORBIDDEN, "bad_origin", format!("origin '{o}' is not allowed")).into_response();
            }
            (None, true) => {
                return ApiError(StatusCode::FORBIDDEN, "bad_origin", "Inspector actions need the workspace Origin".into())
                    .into_response();
            }
            _ => {}
        }
    } else if req.method() != Method::GET && req.method() != Method::HEAD {
        return ApiError(StatusCode::METHOD_NOT_ALLOWED, "read_only", "the workspace never modifies the project".into())
            .into_response();
    }
    let is_api = path.starts_with("/api/");
    let mut resp = next.run(req).await;
    let h = resp.headers_mut();
    h.insert("x-content-type-options", HeaderValue::from_static("nosniff"));
    h.insert("referrer-policy", HeaderValue::from_static("no-referrer"));
    if is_api || path == "/auth" {
        h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    }
    resp
}

const PLACEHOLDER: &str = "<!doctype html><meta charset=utf-8><title>CodeMind</title>\
<body style=\"font-family:system-ui;margin:3rem\"><h1>CodeMind workspace</h1>\
<p>The workspace UI has not been built yet. The API is running: \
<a href=\"/api/health\">/api/health</a>.</p></body>";

pub fn router(state: Arc<AppState>, static_dir: Option<PathBuf>) -> Router {
    let usage = Router::new()
        .route("/api/ui/agent/sessions/{id}/usage", post(ui_usage))
        .route("/api/agent/usage", post(agent_usage))
        .layer(DefaultBodyLimit::max(MAX_USAGE_BYTES));
    let api = Router::new()
        .route("/api/health", get(health))
        .route("/api/graph", get(graph))
        .route("/api/node/{*id}", get(node))
        .route("/api/file-edges", get(file_edges))
        .route("/api/file-edges/{from}/{to}", get(file_edge_pair))
        .route("/api/source", get(source_text))
        .route("/api/files", get(files))
        .route("/api/error", post(post_error))
        .route("/api/slice", post(post_slice))
        .route("/api/readiness", post(post_readiness))
        .route("/api/function/{*id}", get(get_function))
        .route("/api/callers/{*id}", get(get_callers))
        .route("/api/callees/{*id}", get(get_callees))
        .route("/api/related/{*id}", get(get_related))
        .route("/api/session/{id}", get(get_session))
        .route("/api/agent/sessions", post(agent_sessions))
        .route("/api/agent/call", post(agent_call))
        .route("/api/agent/close", post(agent_close))
        .route("/api/agent/refresh", post(agent_refresh))
        .route("/api/ui/whoami", get(ui_whoami))
        .route("/api/ui/agent/sessions", get(ui_sessions))
        .route("/api/ui/agent/sessions/{id}", get(ui_session))
        .route("/api/ui/agent/sessions/{id}/calls/{seq}", get(ui_result))
        .route("/api/ui/agent/sessions/{id}/end", post(ui_end))
        .route("/api/ui/refresh", post(ui_refresh))
        .route("/api/{*rest}", get(api_not_found))
        .layer(DefaultBodyLimit::max(MAX_BODY_BYTES))
        .merge(usage)
        .route("/auth", get(auth_login));
    let app = match static_dir.filter(|d| d.join("index.html").is_file()) {
        Some(dir) => {
            let index = dir.join("index.html");
            api.fallback_service(ServeDir::new(dir).fallback(ServeFile::new(index)))
        }
        None => api.fallback(|| async { Html(PLACEHOLDER) }),
    };
    app.layer(middleware::from_fn_with_state(state.clone(), guard)).with_state(state)
}

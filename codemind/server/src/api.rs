//! HTTP routes. Read-only: only GET/HEAD are accepted.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::Arc;

use axum::body::Bytes;
use axum::extract::rejection::BytesRejection;
use axum::extract::{DefaultBodyLimit, Path, Query, Request, State};
use axum::http::{header, HeaderValue, Method, StatusCode};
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

pub struct AppState {
    pub graph: Graph,
    pub root: PathBuf,
    pub allowed_hosts: Vec<String>,
    pub file_edges: Value,
    pub engine: Engine,
}

impl AppState {
    pub fn new(graph: Graph, root: PathBuf, port: u16, engine: Engine) -> AppState {
        let agg = graph.file_level();
        let file_edges = json!({ "edges": agg.edges, "totals": agg.totals() });
        AppState {
            graph,
            root,
            allowed_hosts: vec![format!("127.0.0.1:{port}"), format!("localhost:{port}")],
            file_edges,
            engine,
        }
    }
}

/// Context routes that take a JSON body. POST is used only to carry the query;
/// nothing on disk changes.
const POST_ROUTES: &[&str] = &["/api/error", "/api/slice", "/api/readiness"];
pub const MAX_BODY_BYTES: usize = 256 * 1024;

pub struct ApiError(StatusCode, &'static str, String);

impl ApiError {
    fn bad(msg: impl Into<String>) -> Self {
        ApiError(StatusCode::BAD_REQUEST, "bad_request", msg.into())
    }
    fn not_found(msg: impl Into<String>) -> Self {
        ApiError(StatusCode::NOT_FOUND, "not_found", msg.into())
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
    Json(json!({
        "status": "ok",
        "schema_version": st.graph.doc.schema_version,
        "project": st.graph.doc.project,
        "counts": st.graph.counts(),
        "context_engine": st.engine.available(),
    }))
}

async fn graph(State(st): Shared, Query(q): Params) -> Result<Response, ApiError> {
    let (file, node) = (q.get("file"), q.get("node"));
    if file.is_some() && node.is_some() {
        return Err(ApiError::bad("give either 'file' or 'node', not both"));
    }
    if let Some(path) = file {
        let doc = st.graph.file_subgraph(path).ok_or_else(|| ApiError::not_found(format!("no file in graph: {path}")))?;
        return Ok(Json(doc).into_response());
    }
    if let Some(id) = node {
        let depth = parse_usize(&q, "depth")?.unwrap_or(1);
        if depth > MAX_DEPTH {
            return Err(ApiError::bad(format!("'depth' must be between 0 and {MAX_DEPTH}")));
        }
        let doc = st.graph.node_subgraph(id, depth).ok_or_else(|| ApiError::not_found(format!("no node: {id}")))?;
        return Ok(Json(doc).into_response());
    }
    if q.contains_key("depth") {
        return Err(ApiError::bad("'depth' requires 'node'"));
    }
    Ok(([(header::CONTENT_TYPE, "application/json")], st.graph.raw.clone()).into_response())
}

async fn node(State(st): Shared, Path(id): Path<String>) -> Result<Json<Value>, ApiError> {
    st.graph.node_details(&id).map(Json).ok_or_else(|| ApiError::not_found(format!("no node: {id}")))
}

async fn file_edges(State(st): Shared) -> Json<Value> {
    Json(st.file_edges.clone())
}

async fn file_edge_pair(State(st): Shared, Path((from, to)): Path<(String, String)>) -> Result<Json<Value>, ApiError> {
    for id in [&from, &to] {
        if st.graph.node(id).map(|n| n.kind != "file").unwrap_or(true) {
            return Err(ApiError::not_found(format!("not a file node: {id}")));
        }
    }
    let edges: Vec<Value> = st.file_edges["edges"]
        .as_array()
        .map(|a| a.iter().filter(|e| e["from"] == from.as_str() && e["to"] == to.as_str()).cloned().collect())
        .unwrap_or_default();
    Ok(Json(json!({"from": from, "to": to, "edges": edges})))
}

fn normalise_rel(path: &str) -> String {
    path.replace('\\', "/").split('/').filter(|s| !s.is_empty() && *s != ".").collect::<Vec<_>>().join("/")
}

// ------------------------------------------------------------------ context engine (Phase 3)

async fn engine_call(st: Arc<AppState>, op: &'static str, args: Value) -> Response {
    let res = tokio::task::spawn_blocking(move || st.engine.call(op, &args)).await;
    let (status, body) = res.unwrap_or_else(|_| {
        (500, json!({"error": {"code": "internal", "message": "context engine task failed"}}))
    });
    (StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR), Json(body)).into_response()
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
    Ok(engine_call(st, "error", json_body(&body)?).await)
}

async fn post_slice(State(st): Shared, body: Result<Bytes, BytesRejection>) -> Result<Response, ApiError> {
    Ok(engine_call(st, "slice", json_body(&body)?).await)
}

async fn post_readiness(State(st): Shared, body: Result<Bytes, BytesRejection>) -> Result<Response, ApiError> {
    Ok(engine_call(st, "readiness", json_body(&body)?).await)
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
        let lang = st.graph.file_by_path.get(&normalise_rel(rel)).map(|&i| st.graph.doc.nodes[i].language.clone());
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
    let language = st.graph.file_by_path.get(&text.path).map(|&i| st.graph.doc.nodes[i].language.clone());
    let mut v = serde_json::to_value(text).unwrap_or_default();
    v["language"] = json!(language);
    Ok(Json(v))
}

async fn files(State(st): Shared) -> Json<Value> {
    let (list, truncated) = source::list_files(&st.root);
    let entries: Vec<Value> = list
        .into_iter()
        .map(|f| {
            let node = st.graph.file_by_path.get(&f.path).map(|&i| &st.graph.doc.nodes[i]);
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

async fn api_not_found(req: Request) -> ApiError {
    ApiError::not_found(format!("no such endpoint: {}", req.uri().path()))
}

/// Reject other hosts (DNS-rebinding defence) and any non-read method.
async fn guard(State(st): Shared, req: Request, next: Next) -> Response {
    let host = req.headers().get(header::HOST).and_then(|h| h.to_str().ok()).unwrap_or("");
    if !st.allowed_hosts.iter().any(|h| h == host) {
        return ApiError(StatusCode::FORBIDDEN, "bad_host", format!("host '{host}' is not allowed")).into_response();
    }
    let is_post_route = POST_ROUTES.contains(&req.uri().path());
    if req.method() == Method::POST && is_post_route {
        // A JSON content type forces a CORS preflight from any other origin (never granted),
        // and an Origin, when sent, must be this server.
        let ctype = req.headers().get(header::CONTENT_TYPE).and_then(|h| h.to_str().ok()).unwrap_or("");
        if !ctype.trim_start().to_ascii_lowercase().starts_with("application/json") {
            return ApiError(StatusCode::UNSUPPORTED_MEDIA_TYPE, "bad_content_type", "send the body as application/json".into())
                .into_response();
        }
        if let Some(origin) = req.headers().get(header::ORIGIN).and_then(|h| h.to_str().ok()) {
            if !st.allowed_hosts.iter().any(|h| origin == format!("http://{h}")) {
                return ApiError(StatusCode::FORBIDDEN, "bad_origin", format!("origin '{origin}' is not allowed")).into_response();
            }
        }
    } else if req.method() != Method::GET && req.method() != Method::HEAD {
        return ApiError(StatusCode::METHOD_NOT_ALLOWED, "read_only", "the workspace API is read-only".into()).into_response();
    }
    let is_api = req.uri().path().starts_with("/api/");
    let mut resp = next.run(req).await;
    let h = resp.headers_mut();
    h.insert("x-content-type-options", HeaderValue::from_static("nosniff"));
    h.insert("referrer-policy", HeaderValue::from_static("no-referrer"));
    if is_api {
        h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    }
    resp
}

const PLACEHOLDER: &str = "<!doctype html><meta charset=utf-8><title>CodeMind</title>\
<body style=\"font-family:system-ui;margin:3rem\"><h1>CodeMind workspace</h1>\
<p>The workspace UI has not been built yet. The API is running: \
<a href=\"/api/health\">/api/health</a>.</p></body>";

pub fn router(state: Arc<AppState>, static_dir: Option<PathBuf>) -> Router {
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
        .route("/api/{*rest}", get(api_not_found))
        .layer(DefaultBodyLimit::max(MAX_BODY_BYTES));
    let app = match static_dir.filter(|d| d.join("index.html").is_file()) {
        Some(dir) => {
            let index = dir.join("index.html");
            api.fallback_service(ServeDir::new(dir).fallback(ServeFile::new(index)))
        }
        None => api.fallback(|| async { Html(PLACEHOLDER) }),
    };
    app.layer(middleware::from_fn_with_state(state.clone(), guard)).with_state(state)
}

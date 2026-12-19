//! HTTP routes. Read-only: only GET/HEAD are accepted.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::Arc;

use axum::extract::{Path, Query, Request, State};
use axum::http::{header, HeaderValue, Method, StatusCode};
use axum::middleware::{self, Next};
use axum::response::{Html, IntoResponse, Response};
use axum::routing::get;
use axum::{Json, Router};
use serde_json::{json, Value};
use tower_http::services::{ServeDir, ServeFile};

use crate::graph::Graph;
use crate::source::{self, SourceError};

pub const MAX_DEPTH: usize = 5;

pub struct AppState {
    pub graph: Graph,
    pub root: PathBuf,
    pub allowed_hosts: Vec<String>,
    pub file_edges: Value,
}

impl AppState {
    pub fn new(graph: Graph, root: PathBuf, port: u16) -> AppState {
        let agg = graph.file_level();
        let file_edges = json!({ "edges": agg.edges, "totals": agg.totals() });
        AppState {
            graph,
            root,
            allowed_hosts: vec![format!("127.0.0.1:{port}"), format!("localhost:{port}")],
            file_edges,
        }
    }
}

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

async fn source_text(State(st): Shared, Query(q): Params) -> Result<Json<Value>, ApiError> {
    let rel = q.get("path").map(String::as_str).unwrap_or("");
    let (start, end) = (parse_usize(&q, "start")?, parse_usize(&q, "end")?);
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
    if req.method() != Method::GET && req.method() != Method::HEAD {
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
        .route("/api/{*rest}", get(api_not_found));
    let app = match static_dir.filter(|d| d.join("index.html").is_file()) {
        Some(dir) => {
            let index = dir.join("index.html");
            api.fallback_service(ServeDir::new(dir).fallback(ServeFile::new(index)))
        }
        None => api.fallback(|| async { Html(PLACEHOLDER) }),
    };
    app.layer(middleware::from_fn_with_state(state.clone(), guard)).with_state(state)
}

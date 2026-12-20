//! Graph loading, indexing, subsets, node details and file-level aggregation.
//!
//! Everything here works from the schema-0.1 graph only: no language knowledge.
//! Aggregation never invents a relationship: every aggregated edge is the
//! projection of one or more existing graph edges onto visible nodes.

use std::collections::{BTreeMap, HashMap, HashSet, VecDeque};

use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Project {
    pub root: String,
    pub languages: Vec<String>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Node {
    pub id: String,
    pub kind: String,
    pub language: String,
    pub name: String,
    pub file: Option<String>,
    pub range: Option<Value>,
    pub signature: Option<String>,
    pub entry_point: bool,
    #[serde(default, skip_serializing_if = "Map::is_empty")]
    pub metadata: Map<String, Value>,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq, Eq)]
pub struct Site {
    pub file: String,
    pub line: u64,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Edge {
    pub from: String,
    pub to: String,
    pub kind: String,
    pub provenance: String,
    pub site: Option<Site>,
    #[serde(default, skip_serializing_if = "Map::is_empty")]
    pub metadata: Map<String, Value>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct GraphDoc {
    pub schema_version: String,
    pub project: Project,
    pub nodes: Vec<Node>,
    pub edges: Vec<Edge>,
}

pub const PROVENANCES: [&str; 3] = ["static", "inferred", "observed"];

/// Stable edge id derived from the edge's identity (schema 0.1 edges carry none).
pub fn edge_id(e: &Edge) -> String {
    let site = e.site.as_ref().map(|s| format!("{}:{}", s.file, s.line)).unwrap_or_default();
    let key = format!("{}|{}|{}|{}", e.from, e.to, e.kind, site);
    let hex = sha1_smol::Sha1::from(key.as_bytes()).digest().to_string();
    format!("e:{}", &hex[..12])
}

pub struct Graph {
    pub doc: GraphDoc,
    pub raw: Vec<u8>,
    pub by_id: HashMap<String, usize>,
    pub edge_ids: Vec<String>,
    pub edge_by_id: HashMap<String, usize>,
    pub parent: Vec<Option<usize>>,
    pub children: Vec<Vec<usize>>,
    pub out_edges: Vec<Vec<usize>>,
    pub in_edges: Vec<Vec<usize>>,
    pub file_by_path: HashMap<String, usize>,
    /// Edges whose endpoints both exist (a validated graph has no others).
    pub live_edges: Vec<usize>,
}

impl Graph {
    pub fn from_bytes(raw: Vec<u8>) -> Result<Graph, String> {
        let doc: GraphDoc = serde_json::from_slice(&raw).map_err(|e| format!("invalid graph JSON: {e}"))?;
        if doc.schema_version != "0.1" {
            return Err(format!("unsupported schema_version {:?} (expected \"0.1\")", doc.schema_version));
        }
        let n = doc.nodes.len();
        let mut by_id = HashMap::with_capacity(n);
        for (i, node) in doc.nodes.iter().enumerate() {
            if by_id.insert(node.id.clone(), i).is_some() {
                return Err(format!("duplicate node id {}", node.id));
            }
        }
        let mut g = Graph {
            raw,
            by_id,
            edge_ids: doc.edges.iter().map(edge_id).collect(),
            edge_by_id: HashMap::new(),
            parent: vec![None; n],
            children: vec![Vec::new(); n],
            out_edges: vec![Vec::new(); n],
            in_edges: vec![Vec::new(); n],
            file_by_path: HashMap::new(),
            live_edges: Vec::new(),
            doc,
        };
        for (i, node) in g.doc.nodes.iter().enumerate() {
            if node.kind == "file" {
                if let Some(f) = &node.file {
                    g.file_by_path.insert(f.clone(), i);
                }
            }
        }
        for (ei, e) in g.doc.edges.iter().enumerate() {
            let (Some(&a), Some(&b)) = (g.by_id.get(&e.from), g.by_id.get(&e.to)) else {
                continue;
            };
            g.live_edges.push(ei);
            g.edge_by_id.insert(g.edge_ids[ei].clone(), ei);
            g.out_edges[a].push(ei);
            g.in_edges[b].push(ei);
            if e.kind == "contains" && g.parent[b].is_none() && a != b {
                g.parent[b] = Some(a);
                g.children[a].push(b);
            }
        }
        Ok(g)
    }

    pub fn node(&self, id: &str) -> Option<&Node> {
        self.by_id.get(id).map(|&i| &self.doc.nodes[i])
    }

    pub fn counts(&self) -> Value {
        let mut kinds: BTreeMap<&str, usize> = BTreeMap::new();
        for n in &self.doc.nodes {
            *kinds.entry(n.kind.as_str()).or_default() += 1;
        }
        let mut prov: BTreeMap<&str, usize> = PROVENANCES.iter().map(|p| (*p, 0)).collect();
        let mut by_kind: BTreeMap<&str, usize> = BTreeMap::new();
        for e in &self.doc.edges {
            *prov.entry(e.provenance.as_str()).or_default() += 1;
            *by_kind.entry(e.kind.as_str()).or_default() += 1;
        }
        json!({
            "files": kinds.get("file").copied().unwrap_or(0),
            "functions": kinds.get("function").copied().unwrap_or(0),
            "classes": kinds.get("class").copied().unwrap_or(0),
            "externals": kinds.get("external").copied().unwrap_or(0),
            "nodes_by_kind": kinds,
            "edges": prov,
            "edges_by_kind": by_kind,
            "edges_total": self.doc.edges.len(),
        })
    }

    fn summary(&self, i: usize) -> Value {
        let n = &self.doc.nodes[i];
        json!({
            "id": n.id, "kind": n.kind, "language": n.language, "name": n.name,
            "file": n.file, "range": n.range, "signature": n.signature, "entry_point": n.entry_point,
        })
    }

    fn edge_entry(&self, ei: usize) -> Value {
        let e = &self.doc.edges[ei];
        let mut v = json!({
            "edge_id": self.edge_ids[ei], "from": e.from, "to": e.to, "kind": e.kind,
            "provenance": e.provenance, "site": e.site,
        });
        if let Some(r) = e.metadata.get("reason") {
            v["reason"] = r.clone();
        }
        if let Some(c) = e.metadata.get("callee") {
            v["callee"] = c.clone();
        }
        v
    }

    // ------------------------------------------------------------- subsets

    /// A schema-valid sub-graph containing `keep` nodes and all edges among them.
    fn subgraph(&self, keep: &HashSet<usize>) -> GraphDoc {
        let nodes = self.doc.nodes.iter().enumerate().filter(|(i, _)| keep.contains(i)).map(|(_, n)| n.clone()).collect();
        let edges = self
            .live_edges
            .iter()
            .map(|&ei| &self.doc.edges[ei])
            .filter(|e| keep.contains(&self.by_id[&e.from]) && keep.contains(&self.by_id[&e.to]))
            .cloned()
            .collect();
        GraphDoc { schema_version: self.doc.schema_version.clone(), project: self.doc.project.clone(), nodes, edges }
    }

    fn add_ancestors(&self, keep: &mut HashSet<usize>) {
        let start: Vec<usize> = keep.iter().copied().collect();
        for mut i in start {
            while let Some(p) = self.parent[i] {
                if !keep.insert(p) {
                    break;
                }
                i = p;
            }
        }
    }

    /// Nodes of one file plus every node one edge away (so all touching edges are kept).
    pub fn file_subgraph(&self, path: &str) -> Option<GraphDoc> {
        self.file_by_path.get(path)?;
        let mut keep: HashSet<usize> = HashSet::new();
        for (i, n) in self.doc.nodes.iter().enumerate() {
            if n.file.as_deref() == Some(path) {
                keep.insert(i);
            }
        }
        let inner: Vec<usize> = keep.iter().copied().collect();
        for i in inner {
            for &ei in self.out_edges[i].iter().chain(self.in_edges[i].iter()) {
                let e = &self.doc.edges[ei];
                keep.insert(self.by_id[&e.from]);
                keep.insert(self.by_id[&e.to]);
            }
        }
        self.add_ancestors(&mut keep);
        Some(self.subgraph(&keep))
    }

    /// Breadth-first neighbourhood over calls/imports (both directions) plus ancestors.
    pub fn node_subgraph(&self, id: &str, depth: usize) -> Option<GraphDoc> {
        let &start = self.by_id.get(id)?;
        let mut keep: HashSet<usize> = HashSet::from([start]);
        let mut queue = VecDeque::from([(start, 0usize)]);
        while let Some((i, d)) = queue.pop_front() {
            if d >= depth {
                continue;
            }
            for &ei in self.out_edges[i].iter().chain(self.in_edges[i].iter()) {
                let e = &self.doc.edges[ei];
                if e.kind == "contains" {
                    continue;
                }
                for end in [&e.from, &e.to] {
                    let j = self.by_id[end];
                    if keep.insert(j) {
                        queue.push_back((j, d + 1));
                    }
                }
            }
        }
        self.add_ancestors(&mut keep);
        Some(self.subgraph(&keep))
    }

    // ------------------------------------------------------------- node details

    pub fn node_details(&self, id: &str) -> Option<Value> {
        let &i = self.by_id.get(id)?;
        let mut callers = Vec::new();
        let mut callees = Vec::new();
        let mut imports = Vec::new();
        let mut imported_by = Vec::new();
        for &ei in &self.in_edges[i] {
            let e = &self.doc.edges[ei];
            let mut entry = self.edge_entry(ei);
            entry["node"] = self.summary(self.by_id[&e.from]);
            match e.kind.as_str() {
                "calls" => callers.push(entry),
                "imports" => imported_by.push(entry),
                _ => {}
            }
        }
        for &ei in &self.out_edges[i] {
            let e = &self.doc.edges[ei];
            let mut entry = self.edge_entry(ei);
            entry["node"] = self.summary(self.by_id[&e.to]);
            match e.kind.as_str() {
                "calls" => callees.push(entry),
                "imports" => imports.push(entry),
                _ => {}
            }
        }
        Some(json!({
            "node": self.doc.nodes[i],
            "parent": self.parent[i].map(|p| self.doc.nodes[p].id.clone()),
            "children": self.children[i].iter().map(|&c| self.summary(c)).collect::<Vec<_>>(),
            "callers": callers,
            "callees": callees,
            "imports": imports,
            "imported_by": imported_by,
        }))
    }

    // ------------------------------------------------------------- aggregation

    fn visible_ancestor(&self, mut i: usize, visible: &dyn Fn(usize) -> bool) -> Option<usize> {
        loop {
            if visible(i) {
                return Some(i);
            }
            i = self.parent[i]?;
        }
    }

    /// Project every non-contains edge onto the nearest visible ancestors of its
    /// endpoints and group by (from, to, kind). Edges into external nodes and
    /// edges collapsing onto a single visible node are dropped (and counted).
    pub fn aggregate(&self, visible: &dyn Fn(usize) -> bool) -> Aggregation {
        let mut groups: BTreeMap<(String, String, String), Vec<usize>> = BTreeMap::new();
        let mut agg = Aggregation::default();
        for &ei in &self.live_edges {
            let e = &self.doc.edges[ei];
            if e.kind == "contains" {
                agg.dropped_contains += 1;
                continue;
            }
            if e.kind == "reads" {
                // Context-engine relationship (function -> constant/import): never drawn on the map.
                agg.dropped_reads += 1;
                continue;
            }
            let (a, b) = (self.by_id[&e.from], self.by_id[&e.to]);
            if self.doc.nodes[b].kind == "external" || self.doc.nodes[a].kind == "external" {
                agg.dropped_external += 1;
                continue;
            }
            let (Some(va), Some(vb)) = (self.visible_ancestor(a, visible), self.visible_ancestor(b, visible)) else {
                agg.dropped_hidden += 1;
                continue;
            };
            if va == vb {
                agg.dropped_internal += 1;
                continue;
            }
            let key = (self.doc.nodes[va].id.clone(), self.doc.nodes[vb].id.clone(), e.kind.clone());
            groups.entry(key).or_default().push(ei);
        }
        for ((from, to, kind), eis) in groups {
            agg.underlying_total += eis.len();
            agg.edges.push(self.aggregated_edge(from, to, kind, &eis));
        }
        agg
    }

    fn aggregated_edge(&self, from: String, to: String, kind: String, eis: &[usize]) -> AggregatedEdge {
        let mut prov: BTreeMap<String, usize> = PROVENANCES.iter().map(|p| (p.to_string(), 0)).collect();
        for &ei in eis {
            *prov.entry(self.doc.edges[ei].provenance.clone()).or_default() += 1;
        }
        let total = eis.len();
        let style = if prov["static"] == total {
            "static"
        } else if prov["static"] == 0 && prov["observed"] == 0 {
            "inferred"
        } else {
            "mixed"
        };
        AggregatedEdge {
            id: format!("{kind}|{from}|{to}"),
            from,
            to,
            kind,
            count: total,
            provenance: prov,
            style: style.to_string(),
            underlying: eis.iter().map(|&ei| self.edge_entry(ei)).collect(),
        }
    }

    pub fn file_level(&self) -> Aggregation {
        let nodes = &self.doc.nodes;
        self.aggregate(&|i| nodes[i].kind == "file")
    }
}

#[derive(Debug, Default, Serialize)]
pub struct AggregatedEdge {
    pub id: String,
    pub from: String,
    pub to: String,
    pub kind: String,
    pub count: usize,
    pub provenance: BTreeMap<String, usize>,
    pub style: String,
    pub underlying: Vec<Value>,
}

#[derive(Debug, Default)]
pub struct Aggregation {
    pub edges: Vec<AggregatedEdge>,
    pub underlying_total: usize,
    pub dropped_contains: usize,
    pub dropped_reads: usize,
    pub dropped_external: usize,
    pub dropped_internal: usize,
    pub dropped_hidden: usize,
}

impl Aggregation {
    pub fn totals(&self) -> Value {
        json!({
            "aggregated_edges": self.edges.len(),
            "underlying_edges": self.underlying_total,
            "dropped": {
                "contains": self.dropped_contains,
                "reads": self.dropped_reads,
                "external_target": self.dropped_external,
                "same_file": self.dropped_internal,
                "outside_any_file": self.dropped_hidden,
            },
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn graph() -> Graph {
        let doc = json!({
            "schema_version": "0.1",
            "project": {"root": "/p", "languages": ["python"]},
            "nodes": [
                {"id": "python:<external>::os.getcwd", "kind": "external", "language": "python", "name": "os.getcwd", "file": null, "range": null, "signature": null, "entry_point": false},
                {"id": "python:a.py", "kind": "file", "language": "python", "name": "a.py", "file": "a.py", "range": {"start": [1,0], "end": [9,0]}, "signature": null, "entry_point": false},
                {"id": "python:a.py::f", "kind": "function", "language": "python", "name": "f", "file": "a.py", "range": {"start": [1,0], "end": [3,0]}, "signature": "def f()", "entry_point": false},
                {"id": "python:a.py::g", "kind": "function", "language": "python", "name": "g", "file": "a.py", "range": {"start": [4,0], "end": [6,0]}, "signature": "def g()", "entry_point": false},
                {"id": "python:b.py", "kind": "file", "language": "python", "name": "b.py", "file": "b.py", "range": {"start": [1,0], "end": [5,0]}, "signature": null, "entry_point": false},
                {"id": "python:b.py::h", "kind": "function", "language": "python", "name": "h", "file": "b.py", "range": {"start": [1,0], "end": [2,0]}, "signature": "def h()", "entry_point": false}
            ],
            "edges": [
                {"from": "python:a.py", "to": "python:a.py::f", "kind": "contains", "provenance": "static", "site": {"file": "a.py", "line": 1}},
                {"from": "python:a.py", "to": "python:a.py::g", "kind": "contains", "provenance": "static", "site": {"file": "a.py", "line": 4}},
                {"from": "python:a.py", "to": "python:b.py", "kind": "imports", "provenance": "static", "site": {"file": "a.py", "line": 1}},
                {"from": "python:a.py::f", "to": "python:a.py::g", "kind": "calls", "provenance": "static", "site": {"file": "a.py", "line": 2}},
                {"from": "python:a.py::f", "to": "python:b.py::h", "kind": "calls", "provenance": "static", "site": {"file": "a.py", "line": 2}},
                {"from": "python:a.py::g", "to": "python:<external>::os.getcwd", "kind": "calls", "provenance": "static", "site": {"file": "a.py", "line": 5}},
                {"from": "python:a.py::g", "to": "python:b.py::h", "kind": "calls", "provenance": "inferred", "site": {"file": "a.py", "line": 5}, "metadata": {"reason": "name_match"}},
                {"from": "python:b.py", "to": "python:b.py::h", "kind": "contains", "provenance": "static", "site": {"file": "b.py", "line": 1}}
            ]
        });
        Graph::from_bytes(serde_json::to_vec(&doc).unwrap()).unwrap()
    }

    #[test]
    fn file_level_aggregation() {
        let g = graph();
        let agg = g.file_level();
        assert_eq!(agg.edges.len(), 2);
        let calls = agg.edges.iter().find(|e| e.kind == "calls").unwrap();
        assert_eq!((calls.from.as_str(), calls.to.as_str(), calls.count), ("python:a.py", "python:b.py", 2));
        assert_eq!(calls.style, "mixed");
        assert_eq!((calls.provenance["static"], calls.provenance["inferred"]), (1, 1));
        assert_eq!(calls.underlying.len(), 2);
        let imports = agg.edges.iter().find(|e| e.kind == "imports").unwrap();
        assert_eq!((imports.count, imports.style.as_str()), (1, "static"));
        // conservation: every non-contains edge is aggregated or dropped for a stated reason
        let non_contains = g.doc.edges.iter().filter(|e| e.kind != "contains").count();
        assert_eq!(agg.underlying_total + agg.dropped_external + agg.dropped_internal + agg.dropped_hidden, non_contains);
        assert_eq!((agg.dropped_external, agg.dropped_internal), (1, 1));
    }

    #[test]
    fn expanded_file_projects_to_functions() {
        let g = graph();
        let nodes = &g.doc.nodes;
        // a.py expanded: its functions visible, b.py collapsed
        let agg = g.aggregate(&|i| nodes[i].file.as_deref() == Some("a.py") && nodes[i].kind == "function" || nodes[i].id == "python:b.py");
        let ids: Vec<_> = agg.edges.iter().map(|e| (e.from.as_str(), e.to.as_str(), e.kind.as_str(), e.count)).collect();
        assert!(ids.contains(&("python:a.py::f", "python:a.py::g", "calls", 1)));
        assert!(ids.contains(&("python:a.py::f", "python:b.py", "calls", 1)));
        assert!(ids.contains(&("python:a.py::g", "python:b.py", "calls", 1)));
        // the file-level import has no visible source (a.py itself is hidden) -> dropped, not re-attributed
        assert_eq!(agg.dropped_hidden, 1);
    }

    #[test]
    fn subsets_are_closed() {
        let g = graph();
        let sub = g.node_subgraph("python:a.py::f", 1).unwrap();
        let ids: HashSet<_> = sub.nodes.iter().map(|n| n.id.as_str()).collect();
        assert!(ids.contains("python:b.py::h") && ids.contains("python:b.py") && ids.contains("python:a.py"));
        for e in &sub.edges {
            assert!(ids.contains(e.from.as_str()) && ids.contains(e.to.as_str()));
        }
        assert!(g.file_subgraph("nope.py").is_none());
    }

    #[test]
    fn edge_ids_are_stable_and_unique() {
        let g = graph();
        let unique: HashSet<_> = g.edge_ids.iter().collect();
        assert_eq!(unique.len(), g.edge_ids.len());
        assert_eq!(edge_id(&g.doc.edges[0]), g.edge_ids[0]);
        assert!(g.edge_ids[0].starts_with("e:") && g.edge_ids[0].len() == 14);
    }
}

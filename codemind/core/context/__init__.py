"""Phase 3 context engine: error mapping, slices, retrieval and edit readiness.

Language-neutral. Works on the serialised graph document plus the adapters
(for trace formats and tokens) and reads project source as text only.
"""

from codemind.core.context.index import ENGINE_VERSION, GraphIndex
from codemind.core.context.mapping import MappingError, map_error

__all__ = ["ENGINE_VERSION", "GraphIndex", "MappingError", "map_error"]

# polyglot_app (constructed fixture)

A small, **constructed** project with a Python backend, a TypeScript frontend and HTML
templates. CodeMind ships a Python adapter only, so only `backend/` is analysed; the
TypeScript and HTML files are reported as *not analysed*, and the HTTP link between
`frontend/api.ts` and `backend/routes.py` is not in the graph (no cross-language edges).

The Phase 4 tests also run a **test-only** toy adapter (`codemind/tests/support/toy_adapter.py`,
never shipped) over the `.ts` files, to show the bundle engine handles any language the
graph contains without language-specific code. That is not TypeScript support.

"""Language adapters. The core never imports concrete adapters; callers pass them in."""


def default_adapters():
    """All adapters shipped with CodeMind (Phase 1: Python only)."""
    from codemind.adapters.python import PythonAdapter

    return [PythonAdapter()]

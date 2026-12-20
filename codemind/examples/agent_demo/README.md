# agent_demo (constructed fixture)

A small, **constructed** project for the Phase 4 tests and the Inspector tour. It is not
real-world code and none of its output was observed at runtime.

* `inventory/stock.py::reserve` has a deliberate off-by-one bug: reserving exactly the
  remaining quantity raises `OutOfStock`.
* `traces/reserve_all.txt` is a **constructed** traceback for that bug (written by hand to
  match the code's line numbers; it was not produced by running the code).
* `inventory/trap.py` writes a marker file if it is ever imported or executed. CodeMind
  must never do either; the tests check that the marker never appears.

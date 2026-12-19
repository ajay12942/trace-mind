"""Generate a synthetic Python project for scale testing the workspace.

    python codemind/examples/generate_large.py <out-dir> [--files 300] [--seed 7]

Deterministic for a given seed. Each module has a class and a few functions,
imports 2-3 other modules, calls into them (static edges) and makes some
attribute calls on unknown objects (inferred edges).
"""

from __future__ import annotations

import argparse
import random
from pathlib import Path


def generate(out: Path, files: int = 300, seed: int = 7) -> list[Path]:
    rng = random.Random(seed)
    packages = max(1, files // 20)
    modules = [(f"pkg{p:02d}", f"mod{m:03d}") for m in range(files) for p in [m % packages]]
    written = []
    for pkg in sorted({p for p, _ in modules}):
        (out / "src" / pkg).mkdir(parents=True, exist_ok=True)
        (out / "src" / pkg / "__init__.py").write_text("")
    for i, (pkg, mod) in enumerate(modules):
        deps = sorted({rng.randrange(files) for _ in range(rng.randint(1, 3))} - {i})
        lines = ['"""Synthetic module."""', ""]
        for d in deps:
            dp, dm = modules[d]
            lines.append(f"from src.{dp}.{dm} import helper_{d}, Service{d}")
        lines += ["", "", f"class Service{i}:", "    def run(self, x):", "        return self.step(x) + 1", "",
                  "    def step(self, x):", "        return x * 2", "", ""]
        lines += [f"def helper_{i}(x):", "    return x + 1", "", ""]
        body = [f"    total = helper_{i}(x)"]
        for d in deps:
            body.append(f"    total += helper_{d}(total)")
            body.append(f"    total += Service{d}().run(total)")
        body += ["    obj = make_thing(x)", "    obj.process(total)", "    return total"]
        lines += [f"def entry_{i}(x, make_thing):", *body, ""]
        path = out / "src" / pkg / f"{mod}.py"
        path.write_text("\n".join(lines) + "\n")
        written.append(path)
    return written


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--files", type=int, default=300)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    print(f"wrote {len(generate(a.out, a.files, a.seed))} modules to {a.out}")

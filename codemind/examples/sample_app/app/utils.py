"""Same-file calls: slugify() calls normalize()."""


def normalize(text: str) -> str:
    return text.strip().lower()


def slugify(text: str, sep: str = "-") -> str:
    return sep.join(normalize(text).split())

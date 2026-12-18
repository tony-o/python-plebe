import re

OPS = {
    ">=": lambda a, b: a >= b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    "<": lambda a, b: a < b,
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
}
VERSION = re.compile(r"(\d+(?:\.\d+)*)(.*)")
VERSION_PREFIX = re.compile(r"\d+(\.\d+)*")


def parse_version(v):
    m = VERSION.fullmatch(v.strip())
    if m is None:
        raise ValueError(f"unsupported version: {repr(v)}")
    return m.groups()


def release(v):
    return tuple(int(x) for x in parse_version(v)[0].split("."))


def sort_key(v):
    rel = list(release(v))
    while len(rel) > 1 and rel[-1] == 0:
        rel.pop()
    suffix = re.sub(r"[.\-_]", "", parse_version(v)[1].lower())
    if suffix.startswith("post"):
        rank = 2
    elif not suffix:
        rank = 1
    elif suffix.startswith("dev"):
        rank = -1
    else:
        rank = 0
    pieces = tuple(
        (1, int(p), "") if p.isdigit() else (0, 0, p)
        for p in re.findall(r"\d+|\D+", suffix)
    )
    return tuple(rel), rank, pieces


def clause_contains(clause, version):
    m = re.fullmatch(r"(~=|>=|<=|==|!=|>|<)\s*(\S+)", clause)
    if m is None:
        raise ValueError(f"unsupported version specifier: {repr(clause)}")
    op, rhs = m.groups()
    if rhs.endswith(".*"):
        if op not in ("==", "!="):
            raise ValueError(f"unsupported version specifier: {repr(clause)}")
        prefix = release(rhs[:-2])
        hit = release(version)[: len(prefix)] == prefix
        return hit if op == "==" else not hit
    vsk = sort_key(version)
    rsk = sort_key(rhs)
    if op == "~=":
        prefix = release(rhs)[:-1]
        if not prefix:
            raise ValueError(f"unsupported version specifier: {clause!r}")
        return vsk >= rsk and release(version)[: len(prefix)] == prefix
    return OPS[op](vsk, rsk)


def contains(spec, version):
    return all(
        clause_contains(c, version)
        for c in filter(None, (c.strip() for c in spec.split(",")))
    )

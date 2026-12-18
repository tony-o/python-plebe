import re
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib


def normalize(name):
    return re.sub(r"[-_.]+", "-", name).lower()


PEP723 = re.compile(r"(?m)^# /// script$\s((?:^#(?: .*)?$\s)+)^# ///$")


DIRECT = re.compile(r"\s*[A-Za-z0-9][A-Za-z0-9._-]*\s*(?:\[[^\]]*\])?\s*@")


def parse_requirement(line):
    if DIRECT.match(line) is not None:
        name = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", line).group(1)
        return name, "", ";" in line.split("@", 1)[1]
    m = re.match(
        r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*([^;]*)(;|$)",
        line,
    )
    return (
        m.group(1),
        m.group(2).strip().strip("()").replace(" ", ""),
        m.group(3) == ";",
    )


def read_pyproject(directory):
    path = directory.joinpath("pyproject.toml")
    if path.is_file():
        project = tomllib.loads(path.read_text()).get("project")
        if project is not None:
            return list(project.get("dependencies", []))
    return None


def read_pep723(script):
    if script is not None and script.is_file():
        m = PEP723.search(script.read_text())
        if m:
            body = "".join(
                ln[2:] if ln.startswith("# ") else ln[1:]
                for ln in m.group(1).splitlines(True)
            )
            return list(tomllib.loads(body).get("dependencies", []))
    return None


def read_requirements(directory):
    path = directory.joinpath("requirements.txt")
    if not path.is_file():
        return None
    reqs = []
    for line in path.read_text().splitlines():
        line = re.sub(r"(^|\s)#.*", "", line).strip()
        if line and not line.startswith(("-", ".", "/")) and "://" not in line:
            reqs.append(line)
    return reqs


def search_chain(start):
    root = Path.cwd().resolve()
    chain = [start, *start.parents]
    return chain[: chain.index(root) + 1] if root in chain else [root]


def find_manifest(script, start):
    chain = search_chain(start)
    for reader in (read_pyproject, None, read_requirements):
        if reader is None:
            found = read_pep723(script)
            if found is not None:
                return found
            continue
        for directory in chain:
            found = reader(directory)
            if found is not None:
                return found
    return None

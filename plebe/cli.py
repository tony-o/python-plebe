import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from plebe import requirement as lreq

ROOT = Path(".plebe")
COMPILED = (".so", ".pyd", ".dylib")
USAGE = (
    "usage: plebe [install] SPEC [SPEC ...] "
    """[--dry-run] [--wheels-only] [-- PIP_ARGS ...]

SPEC is name=VERSION, a version prefix:
  graphene=2        newest 2.x
  graphene=2.1      newest 2.1.x
  graphene=2.1.9    exactly 2.1.9
or anything pip accepts: graphene, 'graphene>=2,<3', graphene==2.1.9

Prebuilt wheels are used wherever they exist. A package with no wheel is built
from source, which runs its build script, and plebe says so. That also happens
while resolving, so --dry-run can run build scripts too. --wheels-only refuses
to build anything.

Everything after -- goes to pip, e.g. -- --index-url https://example/simple
"""
)
RESOLUTION_FAILED = re.compile(
    r"find a version|No matching distribution|ResolutionImpossible"
)


class Error(Exception):
    pass


class ResolutionError(Error):
    pass


def to_requirement(arg):
    m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)=(\d+(?:\.\d+)*)", arg)
    if m is None:
        return arg
    name, version = m.groups()
    return (
        f"{name}=={version}"
        if version.count(".") >= 2
        else f"{name}=={version}.*"
    )


def pip(*args):
    result = subprocess.run(
        [sys.executable, "-m", "pip", "--disable-pip-version-check", *args],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        lines = list(dict.fromkeys(result.stderr.strip().splitlines()))
        message = f"pip {args[0]} failed:\n" + "\n".join(lines)
        if RESOLUTION_FAILED.search(result.stderr):
            raise ResolutionError(message)
        raise Error(message)
    return result


def only_binary(binary_only):
    return ["--only-binary=:all:"] if binary_only else ["--prefer-binary"]


def resolve_once(requirements, pip_args, binary_only):
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.json"
        pip(
            "install",
            "--dry-run",
            "--ignore-installed",
            "--no-input",
            *only_binary(binary_only),
            "--report",
            str(report),
            *pip_args,
            *requirements,
        )
        return [
            {
                "metadata": item["metadata"],
                "source": not item["download_info"]["url"].endswith(".whl"),
            }
            for item in json.loads(report.read_text())["install"]
        ]


def resolve(requirements, pip_args, wheels_only=False):
    try:
        return resolve_once(requirements, pip_args, True)
    except ResolutionError as e:
        if wheels_only:
            raise Error(
                "pip could not resolve that with prebuilt wheels only. A "
                "package in the tree probably ships only source (graphene 2's "
                "`promise` does). Drop --wheels-only to let pip build it, "
                f"which runs that package's build script.\n\n{e}"
            ) from None
    return resolve_once(requirements, pip_args, False)


def pin_changes(metadata, tree):
    path = destination(metadata) / "pyproject.toml"
    try:
        old = set(
            lreq.tomllib.loads(path.read_text())["project"]["dependencies"]
        )
    except (OSError, KeyError, ValueError):
        return set(), set()
    new = set(pins(metadata, tree))
    return old - new, new - old


def destination(metadata):
    return ROOT / lreq.normalize(metadata["name"]) / metadata["version"]


def pins(metadata, tree):
    found = []
    for requirement in metadata.get("requires_dist", []):
        if re.search(r"extra\s*==", requirement):
            continue
        name = lreq.parse_requirement(requirement)[0]
        version = tree.get(lreq.normalize(name))
        if version is not None:
            found.append(f"{name}=={version}")
    return found


def install_one(item, tree, pip_args):
    metadata = item["metadata"]
    name, version = metadata["name"], metadata["version"]
    dest = destination(metadata)
    if dest.exists():
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "package"
        pip(
            "install",
            "--no-deps",
            "--no-compile",
            "--ignore-installed",
            "--no-input",
            *only_binary(not item["source"]),
            "--target",
            str(target),
            *pip_args,
            f"{name}=={version}",
        )
        shutil.rmtree(target / "bin", ignore_errors=True)
        compiled = [
            p.name for p in target.rglob("*") if p.name.endswith(COMPILED)
        ]
        if compiled:
            raise Error(
                f"{name} {version} contains compiled modules ({compiled[0]}), "
                "which plebe cannot load under a versioned name"
            )
        lines = "".join(f'  "{pin}",\n' for pin in pins(metadata, tree))
        (target / "pyproject.toml").write_text(
            f"[project]\nname = '{name}'\nversion = '{version}'\n"
            f"dependencies = [\n{lines}]\n"
        )
        staging = dest.parent / f".{dest.name}.partial-{os.getpid()}"
        try:
            shutil.move(str(target), str(staging))
            try:
                os.replace(staging, dest)
            except OSError:
                if not dest.exists():
                    raise
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    return True


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    pip_args = []
    if "--" in argv:
        i = argv.index("--")
        argv, pip_args = argv[:i], argv[i + 1 :]
    dry_run = "--dry-run" in argv
    wheels_only = "--wheels-only" in argv
    specs = [a for a in argv if a not in ("--dry-run", "--wheels-only")]
    if specs[:1] == ["install"]:
        specs = specs[1:]
    if not specs or any(a in ("-h", "--help") for a in specs):
        sys.stdout.write(USAGE)
        return 0 if specs else 2

    try:
        plan = resolve(
            [to_requirement(a) for a in specs], pip_args, wheels_only
        )
        tree = {
            lreq.normalize(i["metadata"]["name"]): i["metadata"]["version"]
            for i in plan
        }
        for item in sorted(
            plan, key=lambda i: lreq.normalize(i["metadata"]["name"])
        ):
            m = item["metadata"]
            label = f"{m['name']} {m['version']}"
            if dry_run:
                note = " (from source)" if item["source"] else ""
                print(f"would install {label}{note}")
            elif destination(m).exists():
                print(f"already installed {label}")
                old, new = pin_changes(m, tree)
                if old or new:
                    print(
                        f"warning: {label} was installed earlier with "
                        f"{', '.join(sorted(old)) or 'no pins'} but this tree "
                        f"resolves {', '.join(sorted(new)) or 'nothing'}; "
                        "keeping the existing install",
                        file=sys.stderr,
                    )
            else:
                if item["source"]:
                    print(
                        f"building {label} from source: it has no wheel, "
                        "so this runs its build script"
                    )
                install_one(item, tree, pip_args)
                print(f"installed {label}")
    except Error as e:
        print(f"plebe: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

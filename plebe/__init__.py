import functools
import os
import sys
import sysconfig
from importlib.abc import MetaPathFinder
from importlib.machinery import ModuleSpec, PathFinder
from importlib.util import spec_from_file_location
from pathlib import Path

import plebe.version as lvers
import plebe.imprt as limprt
import plebe.requirement as lreq

SKIP = {"__pycache__", "bin", "pyproject.toml"}


@functools.lru_cache(maxsize=None)
def is_stdlib(name):
    names = getattr(sys, "stdlib_module_names", None)
    if names is not None:
        return name in names
    if name in sys.builtin_module_names:
        return True
    stdlib = sysconfig.get_paths()["stdlib"]
    return os.path.exists(os.path.join(stdlib, name)) or os.path.exists(
        os.path.join(stdlib, name + ".py")
    )


class Plebe(MetaPathFinder):
    passthrough = frozenset()

    def find_spec(self, fullname, path, target=None):
        top, dot, _ = fullname.partition(".")
        name, _, ver = top.partition("__")

        self._load()
        versions = self.mods.get(name)
        if not versions:
            return None

        if not ver and (is_stdlib(name) or name in self.passthrough):
            return None

        want = ver.replace("_", ".")
        if (
            want
            and want not in versions
            and not lvers.VERSION_PREFIX.fullmatch(want)
        ):
            return None
        found = want if want in versions else self._pick(versions, want)
        if found is None:
            return None

        canonical = f"{name}__{found.replace('.', '_')}"
        if top != canonical:
            return ModuleSpec(
                fullname,
                limprt.AliasLoader(canonical + fullname[len(top) :]),
            )

        data = versions[found]
        deps = self._resolve(data["dist"], found)
        if dot:
            spec = PathFinder.find_spec(fullname, path)
            if (
                spec is not None
                and spec.origin
                and spec.origin.endswith(".py")
            ):
                spec.loader = limprt.ScopedLoader(fullname, spec.origin, deps)
            return spec

        module = data["modules"][name]
        return spec_from_file_location(
            fullname,
            module["file"],
            loader=limprt.ScopedLoader(fullname, module["file"], deps),
            submodule_search_locations=module["search"],
        )

    def _pick(self, versions, prefix="", spec=""):
        want = lvers.release(prefix) if prefix else ()
        ok = [
            v
            for v in versions
            if lvers.release(v)[: len(want)] == want
            and lvers.contains(spec, v)
        ]
        return max(ok, key=lvers.sort_key) if ok else None

    def _resolve(self, dist, ver):
        data = self.vs[dist][ver]
        deps = {m: f"{m}__{ver.replace('.', '_')}" for m in data["modules"]}
        for dep in data["deps"]:
            dname, spec, conditional = lreq.parse_requirement(dep)
            dname = lreq.normalize(dname)
            picked = self._pick(self.vs.get(dname, {}), spec=spec)
            if picked is None:
                if conditional:
                    continue
                raise ModuleNotFoundError(
                    f"{dist} {ver} needs {dep}, which is not installed"
                )
            for m in self.vs[dname][picked]["modules"]:
                deps[m] = f"{m}__{picked.replace('.', '_')}"
        return deps

    def _load(self):
        if hasattr(self, "vs"):
            return
        self.vs = self._cache()
        self.mods = {}
        for dist, versions in self.vs.items():
            for ver, data in versions.items():
                for module in data["modules"]:
                    self.mods.setdefault(module, {})[ver] = {
                        **data,
                        "dist": dist,
                    }

    def _modules(self, root, dirname):
        if (root / "__init__.py").is_file():
            return {
                dirname: {"file": root / "__init__.py", "search": [str(root)]}
            }
        modules = {}
        for e in os.scandir(root):
            if e.name in SKIP or e.name.endswith((".dist-info", ".egg-info")):
                continue
            p = Path(e.path)
            if e.is_dir() and (p / "__init__.py").is_file():
                modules[e.name] = {
                    "file": p / "__init__.py",
                    "search": [str(p)],
                }
            elif (
                e.is_file()
                and e.name.endswith(".py")
                and e.name != "__init__.py"
            ):
                modules[e.name[:-3]] = {"file": p, "search": None}
        return modules

    def _cache(self, path="."):
        mpath = os.path.join(path, ".plebe")
        if not os.path.isdir(mpath):
            return {}
        ms = {}
        for m in os.scandir(mpath):
            if not m.is_dir() or m.name.startswith("."):
                continue
            for v in os.scandir(m.path):
                if not v.is_dir() or v.name.startswith("."):
                    continue
                try:
                    lvers.parse_version(v.name)
                except ValueError:
                    continue
                root = Path(os.path.abspath(v.path))
                pyproject = root / "pyproject.toml"
                deps = []
                if pyproject.exists():
                    deps = (
                        lreq.tomllib.loads(pyproject.read_text())
                        .get("project", {})
                        .get("dependencies", [])
                    )
                ms.setdefault(lreq.normalize(m.name), {})[v.name] = {
                    "path": root,
                    "deps": deps,
                    "modules": self._modules(root, m.name),
                }
        return ms


def patch(noraise=False):
    caller = sys._getframe(1).f_globals.get("__file__")
    return limprt.patch(noraise=noraise, finder=_finder, caller=caller)


_finder = Plebe()
sys.meta_path.insert(0, _finder)

import builtins
import importlib
import warnings
from importlib.abc import Loader
from importlib.machinery import ModuleSpec, SourceFileLoader
from pathlib import Path
from importlib import metadata

from plebe import requirement as lreq
from plebe import version as lvers

real_import = builtins.__import__
caller_map = {}
hook_installed = False


def scoped_import(deps):
    def _import(name, globals=None, locals=None, fromlist=(), level=0):
        top, _, rest = name.partition(".")
        if level == 0 and top in deps:
            name = deps[top] + ("." + rest if rest else "")
        return real_import(name, globals, locals, fromlist, level)

    return _import


class ScopedLoader(SourceFileLoader):
    def __init__(self, fullname, path, deps):
        super().__init__(fullname, str(path))
        self.deps = deps

    def exec_module(self, module):
        module.__dict__["__builtins__"] = {
            **builtins.__dict__,
            "__import__": scoped_import(self.deps),
        }
        super().exec_module(module)


class AliasLoader(Loader):
    """Makes `name__1` (or the bare `name`) the very same module as `name__1_0_0`.

    Every spelling has to resolve to one module object. If `name__1` were loaded
    on its own, its relative imports would build a second copy of the package
    (`name__1.types`) beside the one its absolute imports build
    (`name__1_0_0.types`), and classes would no longer match their own bases.
    """

    def __init__(self, canonical):
        self.canonical = canonical

    def create_module(self, spec):
        return importlib.import_module(self.canonical)

    def exec_module(self, module):
        pass


def caller_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level == 0 and caller_map:
        top, _, rest = name.partition(".")
        if top in caller_map:
            name = caller_map[top] + ("." + rest if rest else "")
    return real_import(name, globals, locals, fromlist, level)


def patch(noraise=False, finder=None, caller=None):
    global hook_installed

    if not finder:
        return

    script = Path(caller).resolve() if caller else None
    start = script.parent if script else Path.cwd().resolve()

    requirements = lreq.find_manifest(script, start)
    if requirements is None:
        return

    finder._load()
    mapped = {}
    for requirement in requirements:
        name, spec, conditional = lreq.parse_requirement(requirement)
        dist = lreq.normalize(name)
        picked = finder._pick(finder.vs.get(dist, {}), spec=spec)
        if picked is not None:
            for module in finder.vs[dist][picked]["modules"]:
                mapped[module] = f"{module}__{picked.replace('.', '_')}"
            continue
        site_version = None
        try:
            site_version = metadata.version(name)
        except metadata.PackageNotFoundError:
            pass
        installed = site_version
        if installed is not None and lvers.contains(spec, installed):
            continue
        message = (
            f"{name}{spec} is required but .plebe has no matching version; "
            + (
                f"site-packages has {installed}"
                if installed
                else "it is not installed in site-packages"
            )
        )
        if conditional:
            warnings.warn(
                message + " (conditional requirement, not enforced)",
                stacklevel=3,
            )
            continue
        if not noraise:
            raise ModuleNotFoundError(message)
        warnings.warn(message, stacklevel=3)

    caller_map.clear()
    caller_map.update(mapped)
    if not hook_installed:
        builtins.__import__ = caller_import
        hook_installed = True

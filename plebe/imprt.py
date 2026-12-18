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
scopes = {}
hook_installed = False


def hooked_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level == 0:
        importer = globals.get("__name__") if globals else None
        deps = scopes.get(importer.partition(".")[0]) if importer else None
        if deps is None:
            deps = caller_map
        mapped = deps.get(name.partition(".")[0])
        if mapped:
            name = mapped + name[len(name.partition(".")[0]) :]
    return real_import(name, globals, locals, fromlist, level)


def install_hook():
    global hook_installed, real_import
    if not hook_installed:
        real_import = builtins.__import__
        builtins.__import__ = hooked_import
        hook_installed = True


class ScopedLoader(SourceFileLoader):
    def __init__(self, fullname, path, deps):
        super().__init__(fullname, str(path))
        self.deps = deps

    def exec_module(self, module):
        scopes[module.__name__.partition(".")[0]] = self.deps
        install_hook()
        super().exec_module(module)


class AliasLoader(Loader):

    def __init__(self, canonical):
        self.canonical = canonical

    def create_module(self, spec):
        module = importlib.import_module(self.canonical)
        self.spec = module.__spec__
        return module

    def exec_module(self, module):
        module.__spec__ = self.spec


def patch(noraise=False, finder=None, caller=None):
    if not finder:
        return

    script = Path(caller).resolve() if caller else None
    start = script.parent if script else Path.cwd().resolve()

    requirements = lreq.find_manifest(script, start)
    if requirements is None:
        for directory in lreq.search_chain(start):
            stray = directory.joinpath("pyproject.toml")
            if stray.is_file():
                warnings.warn(
                    f"{stray} has no [project] table, so patch() found no "
                    "dependencies to apply (Poetry's "
                    "[tool.poetry.dependencies] is not read)",
                    stacklevel=3,
                )
                break
        return

    finder._load()
    mapped = {}
    passthrough = set()
    for requirement in requirements:
        name, spec, conditional = lreq.parse_requirement(requirement)
        dist = lreq.normalize(name)
        if lreq.DIRECT.match(requirement):
            warnings.warn(
                f"{name} is a direct URL requirement, so patch() cannot check "
                "its version; it uses whatever is installed",
                stacklevel=3,
            )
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
        for versions in finder.vs.get(dist, {}).values():
            passthrough.update(versions["modules"])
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
    finder.passthrough = frozenset(passthrough)
    install_hook()

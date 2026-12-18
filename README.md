# plebe

plebe lets one Python process import several versions of the same library at the same time, and makes sure each of those libraries gets the versions of *its own* dependencies that it asked for.

Why on earth would I need this? Well, grasshopper, you may need to migrate libraries slowly. Or, test things side by side, or maybe you need one library that has dependencies that conflict with another.  Many reasons, one library to rule them all. 

Eg. you need `graphene` 2.x and 3.x in one program. Graphene 2 needs `graphql-core` 2 and graphene 3 needs `graphql-core` 3, so two versions of `graphql` have to live side by side as well.

**Status:** experimental. It has been run against real graphene 2.1.9 and 3.4.3 together in one process on Python 3.12, each using its own `graphql-core`, and the test suite uses small pure-Python libraries built for the tests. See [Limitations](#limitations).

Requires Python 3.8 or newer (`tomli` is installed on versions older than 3.11).

## Easy example:

```python
import plebe

import graphene__2 as graphene
import graphene__3


class Query3(graphene__3.ObjectType):
    hello = graphene__3.String(description="A typical example")

    def resolve_hello(self, info):
        return "W3rld"


class Query2(graphene.ObjectType):
    hello = graphene.String(description="A typical example")

    def resolve_hello(self, info):
        return "W2rld"


schema3 = graphene__3.Schema(query=Query3)
schema2 = graphene.Schema(query=Query2)

print(schema3.execute("""query SayHello { hello }""").data)
print(schema2.execute("""query SayHello { hello }""").data)
```

## A taste

```
pip install plebe

plebe graphene=2     # graphene 2.x and everything it needs
plebe graphene=3     # graphene 3.x and everything it needs
```

```python
import plebe
import graphene__2 as graphene2   # uses graphql-core 2
import graphene__3 as graphene3   # uses graphql-core 3, in the same process
```

No virtualenv juggling, no subprocesses, no vendored copies to maintain. Each version is imported under its own name, and it gets exactly the dependencies it was installed with.

## The basics

`plebe` creates a folder called `.plebe` that it will place differing versions of the same libraries in. You can do this manually with `plebe graphene=3`.

You can look at the .plebe in the root of this repository as an example:

```
.plebe/
  abclib/
    1.0.0/
      __init__.py
      pyproject.toml
    1.0.1/
      __init__.py
      pyproject.toml
```

Then import `plebe` and ask for versions by putting `__` and the version after the name, with underscores in place of dots:

```python
import plebe

import abclib            # the newest version installed (1.0.1)
import abclib__1_0_0     # exactly 1.0.0
import abclib__1         # the newest 1.x
import abclib__1_0       # the newest 1.0.x
```

A few things to know:

1. `.plebe` is read from the current working directory the first time something is imported. It is not re-read after that, so adding a library later needs a restart.
2. A version directory is laid out one of two ways. If it holds `__init__.py` directly, the directory is the package and the library directory's name is its import name. Otherwise it is laid out like `site-packages`: packages (`graphql/`) and single-file modules (`six.py`) side by side, plus a `pyproject.toml` listing the dependencies. That second layout is what `plebe install` writes, and it is how a distribution named `graphql-core` can be imported as `graphql`.
3. Every spelling of a version is the same module object. `abclib`, `abclib__1` and `abclib__1_0_1` all give you one copy, and `abclib__1.sub` is `abclib__1_0_1.sub`. Without that, a package's relative and absolute imports of itself would build two copies of each module.
4. A bare `import abclib` is served from `.plebe` whenever `abclib` exists there, even if a different version is installed in `site-packages`. `plebe` does this as soon as you import it. You don't need `patch()` for that. Two kinds of name are never served this way: a standard-library name (a `.plebe/json/` can't replace `json`; ask for it as `json__9_9_9` if you really want it), and a name `patch()` decided to leave to a normal import (see below).

## Installing packages

`plebe install` puts a package and everything it depends on into `.plebe`, one directory per distribution and version:

```
plebe install graphene=2        # the newest 2.x
plebe install graphene=3
plebe install graphene=2.1      # the newest 2.1.x
plebe install graphene=2.1.9    # exactly 2.1.9
plebe install 'graphene>=2,<3'  # anything pip accepts also works
```

`install` is optional (`plebe graphene=2` does the same), and `python -m plebe` runs it too. It always installs into `.plebe` in the current directory, which is where the loader looks.

After `plebe install graphene=2` and `plebe install graphene=3`:

```
.plebe/
  graphene/2.1.9/        graphene/, graphene-2.1.9.dist-info/, pyproject.toml
  graphene/3.4.3/
  graphql-core/2.3.2/    graphql/, ...
  graphql-core/3.2.14/
  promise/2.3/   rx/1.6.3/   six/1.17.0/   ...
```

```python
import plebe
import graphene__2 as g2, graphene__3 as g3   # each with its own graphql-core
```

How install works:

1. It asks pip to resolve the full dependency tree for the requested package, as if installing it into an empty environment. That gives one consistent set of versions for that package.
2. Each package in that tree is installed on its own into its own directory with `pip install --no-deps --target`. Anything already in `.plebe` at that version is skipped.
3. Each package's `pyproject.toml` pins the exact versions that were resolved for it (`graphql-core==2.3.2`), so loading it later never depends on what else happens to be installed. Optional extras are not installed.

Wheels first, source only when needed:

1. plebe first asks pip to resolve the tree using prebuilt wheels only. If that works, no package's build script runs at all.
2. If it can't, because some package ships only source (graphene 2's `promise` does), it resolves again allowing source, still preferring wheels, so only the packages that really have no wheel get built. Each one is announced when it is installed: `building promise 2.3 from source: it has no wheel, so this runs its build script`. The build script has already run once by then, because resolving a source-only package needs its metadata, so a `--dry-run` can run it too.
3. A newer release that ships only source loses to an older release that has a wheel. `plebe install foo` can therefore give you 1.9 when 2.0 is source-only. Ask for the newer one by name (`plebe install foo==2.0`) and it is built.

Flags:

1. `--dry-run` prints what would be installed and writes nothing to `.plebe`. It still resolves, and resolving a package that ships only source means pip builds its metadata, which runs that package's build script. Use `--wheels-only` as well if that matters.
2. `--wheels-only` refuses to build anything. Without it, plebe builds a package from source only when it has no wheel (see above), and tells you each time.
3. Everything after `--` is passed to pip, for example `-- --index-url https://example/simple` or `-- --no-index --find-links ./wheels`.

Packages that contain compiled modules (`.so`, `.pyd`) are refused, with nothing left half-installed. See Limitations.

If one package in the tree fails to install, the packages installed before it stay. Each one is complete, so rerunning the command picks up where it stopped.

## Libraries and their dependencies

A library says what it depends on in its own `pyproject.toml`:

```toml
[project]
name = 'deptest'
version = '1.0.0'
dependencies = [
  "depdeptest>=1.0.0,<2.0"
]
```

When `deptest` 1.0.0 is loaded, `plebe` picks the newest installed `depdeptest` that satisfies `>=1.0.0,<2.0` and uses it for every import that `deptest` makes. That covers plain `import` and `from ... import` lines, imports inside functions, and imports in the library's submodules. `deptest` 2.0.0, loaded in the same process, gets its own `depdeptest` 2.x. Neither sees the other's.

Rules:

1. A library's own name is mapped to its own version, so `from deptest.sub import x` inside `deptest` 1.0.0 stays on 1.0.0.
2. If a dependency can't be satisfied by anything in `.plebe`, loading the library raises `ModuleNotFoundError` with a message saying which requirement failed.
3. Dependencies are resolved one library at a time, each to the newest satisfying version. There is no solver that tries to share versions between libraries.

## `patch()`: your own code

The above covers libraries inside `.plebe`. Your own script and modules are different. A bare `import deptest` in your script would get the newest `deptest`, whatever your project actually depends on. `plebe.patch()` fixes that by applying your project's declared dependencies to your own imports:

```python
import plebe
plebe.patch()

import deptest       # whatever your manifest says, e.g. the newest 1.x
```

`patch()` takes no version pins. It reads your project's own dependency list and resolves it the same way a library's dependencies are resolved.

**Where it looks for your dependency list**, in this order:

1. The nearest `pyproject.toml` that has a `[project]` table.
2. PEP 723 inline metadata at the top of the calling script (a `# /// script` block with `dependencies = [...]`).
3. The nearest `requirements.txt`. Plain requirement lines are read. `-r`, `-e`, URLs and paths are skipped.

A `pyproject.toml` with no `[project]` table (a Poetry 1.x `[tool.poetry.dependencies]`, for instance) is not read. If that is all `patch()` finds, it warns, so "nothing happened" doesn't look like "it worked".

The first one found wins, and they are not merged. The search starts in the calling script's directory and goes up to the working directory (the same directory `.plebe` is read from), and never above it. If the script lives outside the working directory, the working directory's own manifest is used. If there is no manifest at all, `patch()` does nothing.

**What `patch()` does with each requirement:**

1. If `.plebe` has a satisfying version, your imports of that name map to it.
2. If `.plebe` has nothing but `site-packages` has a version that satisfies the requirement, the import falls through and no warnings or errors raised. plebe's finder also won't answer a bare import of that name from an older copy in `.plebe`, so you get the `site-packages` one.
3. Otherwise it raises `ModuleNotFoundError`, naming the requirement and what `site-packages` has (or that it isn't installed there). This is on purpose: it should never quietly hand you the wrong version.
4. With `plebe.patch(noraise=True)`, case 3 becomes a warning and the import falls through. This can cause unexpected behavior, use this option very carefully and wisely.

**Names that exist in `.plebe` but that your manifest doesn't mention get their newest version, with no warning.**

patch() only redirects the names your manifest lists. graphene is listed, so it goes to 2.1.9. graphql isn't, so it isn't redirected, and plebe falls back to its plain rule for any name in .plebe: the newest version installed. You get graphql-core 3.2.14 even though the graphene you just imported uses 2.3.2. Nothing warns you, because as far as plebe can tell you never asked for a particular version.

```python
import plebe
plebe.patch()

import graphene      # declared: you get graphene 2.1.9
import graphql       # not declared anywhere in your manifest, this will get graphql-core 3.X if 3.X is installed.
```

**Requirements with environment markers** (like `foo>=1; sys_platform == "win32"`) are not evaluated. They are resolved from `.plebe` if possible. If not, `patch()` emits a warning and falls through without raising, since the marker may mean the requirement doesn't apply on this machine. This means a platform-specific dependency that really doesn't apply here will still produce a warning.

**How it works:** plebe wraps `builtins.__import__` once for the whole process. That happens when `patch()` runs, and also the first time anything is loaded from `.plebe`, because a library's scoping needs it. The wrapper looks at which module is importing: code loaded from `.plebe` gets the versions it was installed with, and everything else, including third-party libraries in `site-packages`, gets your project's map. No library gets its own copy of the builtins, so things like `gettext.install()` and `unittest.mock.patch("builtins.open")` work inside libraries loaded through plebe.

## Version rules

Supported specifiers: `>=`, `<=`, `>`, `<`, `==`, `!=`, `~=` (compatible release), and the wildcard forms `==1.*` and `!=1.*`. Join several with commas.

Versions compare by their numeric release first, then by any suffix as text, with digits in the suffix compared as numbers. The order is dev, then pre-releases (`a` < `b` < `rc`), then the final release, then post-releases. `1.0` equals `1.0.0`, and `rc10` is newer than `rc2`. Anything else, like `===`, epochs (`1!2.0`) or local versions (`+local`), is not supported. An unsupported specifier raises a clear `ValueError`.

## Limitations

Some of these are inherent to the approach and some just aren't built yet.

### Inherent to the approach

1. **C extensions don't work.** Python derives a compiled module's init symbol from its name, so a module loaded under a versioned alias can't be found. Imports made from C code aren't scoped either. Pure-Python libraries are fine. `plebe install` refuses a package that contains compiled modules.
2. **Dynamic imports bypass the scoping.** `importlib.import_module("x")` and plugin or entry-point loaders don't go through `__import__`. plebe only wraps `__import__`, so `importlib.import_module("pk")` returns the newest `pk` even when your manifest asks for 1.x. Wrapping `importlib.import_module` is planned. Strings that name modules in config files will still go around it.
3. **Objects from different versions don't mix.** A graphene 2 object isn't an instance of graphene 3's classes. Keep the two sides separate. This is intended.
4. **Module names change.** A module's `__name__` becomes something like `graphql__3_2_3`. That shows up in tracebacks and reprs, and in `logging.getLogger(__name__)`, so loggers keyed by name get new names. Code that reads its own metadata through `importlib.metadata` or `pkg_resources`, or looks itself up in `sys.modules` by the plain name, won't find a library that only exists in `.plebe`.
5. **Pickles are tied to the versioned name.** A pickle made in an `plebe` process loads fine in the same process, and in another process that imports `plebe`. It fails with `ModuleNotFoundError` in a process that doesn't use `plebe`, and it won't load against a different version.
6. **Namespace packages.** Some packages split one top-level name across several distributions (`google.*`, `zope.*`). A versioned alias can only point at one directory, so these are expected to break. This hasn't been tried. The loader only recognizes directories that contain an `__init__.py`, so a namespace package is not loaded at all. Graphene and graphql-core are not namespace packages.
7. **Duplication.** Every version carries its own copy of its dependency tree, so memory use and import time grow.
8. **It depends on replacing `builtins.__import__`,** which other tools can also do. plebe wraps whatever `__import__` is current when it installs its wrapper. The suite passes on Python 3.8 to 3.14 on Linux. Windows, macOS and PyPy are untested.
9. **Tooling gets confused.** Debuggers, IDEs, type checkers and coverage tools don't understand names like `deptest__1_0_0`.

### Behavior of `patch()`

1. The process has one map. Calling `patch()` again from a different script replaces the first one.
2. Anything that imported a dependency before `patch()` ran keeps its old binding, so two versions can end up mixed in one process.
3. Everything that isn't loaded from `.plebe` shares your project's map, including `site-packages` libraries. They get your pinned versions, which may not be what they need.
4. Because `__import__` is wrapped for the whole process, it adds a small cost to every import and can conflict with other tools that replace `__import__` later.

### Not built yet

1. **The installer is minimal.** There is no uninstall or list command, no hashes or lockfile (the per-package pins are the only record), and it always writes to `.plebe` in the current directory. Each `plebe install` resolves on its own, so the versions chosen for a later install can differ from an earlier one.
2. **The installer needs pip** (22.2 or newer, for `--report`), and it resolves for the Python it runs under.
3. **Markers are not evaluated** (see above) and **extras are ignored** (`pkg[extra]` resolves `pkg` but not what the extra adds).
4. **No refresh.** The version list is built once from the working directory, and `.plebe` changes aren't picked up.
5. **`__` in a real package name breaks.** `foo__bar` would be read as library `foo`, version `bar`.
6. **A version directory with a non-numeric name** (like `main`) raises a `ValueError` when versions are compared.

## Running the tests

Each test builds a throwaway project in a temp directory and runs it in a subprocess, because `plebe` installs import hooks that apply to the whole process.

The installer tests (`tests/test_cli.py`) need no network. They build a few tiny wheels in a temp directory and point pip at them with `-- --no-index --find-links`.

```
pip install -e '.[dev]'
pytest
```

The tests don't need anything pytest-specific, so `python -m unittest discover -s tests` works too.

The libraries in `.plebe/` (`abclib`, `deptest`, `depdeptest`) are fixtures for `tests/test_base.py` and `tests/test_subdep.py`, which import them from the repository root.

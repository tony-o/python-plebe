import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

PLEBE_DIR = Path(__file__).resolve().parent.parent


class Project:
    def __init__(self, root: Path):
        self.root = root
        self.extra_path: list[Path] = []

    def lib(self, name, version, source, deps=()):
        d = self.root / ".plebe" / name / version
        d.mkdir(parents=True)
        (d / "__init__.py").write_text(textwrap.dedent(source))
        dep_lines = ",\n".join(f'  "{x}"' for x in deps)
        (d / "pyproject.toml").write_text(
            f"[project]\nname = '{name}'\nversion = '{version}'\n"
            + (f"dependencies = [\n{dep_lines}\n]\n" if deps else "")
        )

    def file(self, name, text):
        p = self.root / name
        p.write_text(textwrap.dedent(text))
        return p

    def site_dist(
        self, name, version, import_source="def vers():\n    return %r\n"
    ):
        site = self.root / "site"
        (site / name).mkdir(parents=True, exist_ok=True)
        (site / name / "__init__.py").write_text(import_source % version)
        info = site / f"{name}-{version}.dist-info"
        info.mkdir(exist_ok=True)
        (info / "METADATA").write_text(
            f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
        )
        if site not in self.extra_path:
            self.extra_path.append(site)

    def run(self, code, script="main.py"):
        self.file(script, code)
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(
            [str(PLEBE_DIR), *map(str, self.extra_path)]
        )
        return subprocess.run(
            [sys.executable, script],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )


class PatchTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.p = Project(Path(self._tmp.name))
        self.p.lib("depdeptest", "1.0.0", 'def vers():\n    return "1.0.0"\n')
        self.p.lib("depdeptest", "2.0.0", 'def vers():\n    return "2.0.0"\n')
        for v, spec in (("1.0.0", ">=1.0.0,<2.0"), ("2.0.0", ">=2.0.0,<3.0")):
            self.p.lib(
                "deptest",
                v,
                f"from depdeptest import vers as dvers\n"
                f'def vers():\n    return "{v}"\n'
                f"def depvers():\n    return dvers()\n",
                deps=[f"depdeptest{spec}"],
            )

    def ok(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_pyproject_dependencies_pick_the_matching_version(self):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\ndependencies=['deptest>=1,<2']\n",
        )
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\nimport deptest\nprint(deptest.vers(), deptest.depvers())\n"
            )
        )
        self.assertEqual(out, "1.0.0 1.0.0")

    def test_pep723_inline_metadata(self):
        out = self.ok(
            self.p.run(
                "# /// script\n# dependencies = ['deptest>=1,<2']\n# ///\n"
                "import plebe\nplebe.patch()\nimport deptest\nprint(deptest.vers())\n"
            )
        )
        self.assertEqual(out, "1.0.0")

    def test_requirements_txt(self):
        self.p.file("requirements.txt", "# pinned\ndeptest>=1,<2\n")
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\nimport deptest\nprint(deptest.vers())\n"
            )
        )
        self.assertEqual(out, "1.0.0")

    def test_pyproject_wins_over_requirements_txt(self):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\ndependencies=['deptest>=2,<3']\n",
        )
        self.p.file("requirements.txt", "deptest>=1,<2\n")
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\nimport deptest\nprint(deptest.vers())\n"
            )
        )
        self.assertEqual(out, "2.0.0")

    def test_manifest_is_found_from_the_script_not_the_working_directory(self):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='decoy'\nversion='0'\ndependencies=['deptest>=2,<3']\n",
        )
        (self.p.root / "sub").mkdir()
        (self.p.root / "sub" / "pyproject.toml").write_text(
            "[project]\nname='app'\nversion='0'\ndependencies=['deptest>=1,<2']\n"
        )
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\nimport deptest\nprint(deptest.vers())\n",
                script="sub/main.py",
            )
        )
        self.assertEqual(out, "1.0.0")

    def test_manifest_search_walks_up_from_the_script(self):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='decoy'\nversion='0'\ndependencies=['deptest>=2,<3']\n",
        )
        (self.p.root / "proj" / "pkg").mkdir(parents=True)
        (self.p.root / "proj" / "pyproject.toml").write_text(
            "[project]\nname='app'\nversion='0'\ndependencies=['deptest>=1,<2']\n"
        )
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\nimport deptest\nprint(deptest.vers())\n",
                script="proj/pkg/main.py",
            )
        )
        self.assertEqual(out, "1.0.0")

    def test_manifest_search_stops_at_the_plebe_directory(self):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='stray'\nversion='0'\ndependencies=['deptest>=1,<2']\n",
        )
        inner = Project(self.p.root / "inner")
        inner.root.mkdir()
        for v in ("1.0.0", "2.0.0"):
            inner.lib("deptest", v, f'def vers():\n    return "{v}"\n')
        out = self.ok(
            inner.run(
                "import plebe\nplebe.patch()\nimport deptest\nprint(deptest.vers())\n"
            )
        )
        self.assertEqual(out, "2.0.0")

    def test_script_outside_the_working_directory_uses_the_working_directorys_manifest(
        self,
    ):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\ndependencies=['deptest>=1,<2']\n",
        )
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (Path(outside.name) / "pyproject.toml").write_text(
            "[project]\nname='decoy'\nversion='0'\ndependencies=['deptest>=2,<3']\n"
        )
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\nimport deptest\nprint(deptest.vers())\n",
                script=str(Path(outside.name) / "main.py"),
            )
        )
        self.assertEqual(out, "1.0.0")

    def test_undeclared_name_in_plebe_gets_the_latest(self):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\ndependencies=[]\n",
        )
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\nimport deptest\nprint(deptest.vers())\n"
            )
        )
        self.assertEqual(out, "2.0.0")

    def test_other_caller_modules_share_the_callers_map(self):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\ndependencies=['deptest>=1,<2']\n",
        )
        self.p.file(
            "helper.py",
            "import deptest\ndef v():\n    return deptest.vers()\n",
        )
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\nimport helper\nprint(helper.v())\n"
            )
        )
        self.assertEqual(out, "1.0.0")

    def test_imports_inside_functions_are_scoped_too(self):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\ndependencies=['deptest>=1,<2']\n",
        )
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\n"
                "def f():\n    import deptest\n    return deptest.vers()\n"
                "print(f())\n"
            )
        )
        self.assertEqual(out, "1.0.0")

    def test_libraries_still_use_their_own_dependencies_when_patched(self):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\ndependencies=['deptest>=2,<3']\n",
        )
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\n"
                "import deptest, deptest__1_0_0\n"
                "print(deptest.depvers(), deptest__1_0_0.depvers())\n"
            )
        )
        self.assertEqual(out, "2.0.0 1.0.0")

    def test_stdlib_and_unrelated_imports_are_untouched(self):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\ndependencies=['deptest>=1,<2']\n",
        )
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\nimport json, os.path\nprint(json.dumps([1]))\n"
            )
        )
        self.assertEqual(out, "[1]")

    def test_no_manifest_is_a_noop(self):
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\nimport json\nprint('fine')\n"
            )
        )
        self.assertEqual(out, "fine")

    def test_missing_everywhere_raises_at_patch_time(self):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\ndependencies=['nosuchlib>=1']\n",
        )
        r = self.p.run("import plebe\nplebe.patch()\nprint('unreachable')\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ModuleNotFoundError", r.stderr)
        self.assertIn("nosuchlib", r.stderr)
        self.assertNotIn("unreachable", r.stdout)

    def test_wrong_version_in_site_packages_raises_and_names_both(self):
        self.p.site_dist("sitelib", "2.1.9")
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\ndependencies=['sitelib>=3,<4']\n",
        )
        r = self.p.run("import plebe\nplebe.patch()\nprint('unreachable')\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("sitelib>=3,<4", r.stderr)
        self.assertIn("2.1.9", r.stderr)
        self.assertNotIn("unreachable", r.stdout)

    def test_right_version_in_site_packages_falls_through_silently(self):
        self.p.site_dist("sitelib", "3.2.0")
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\ndependencies=['sitelib>=3,<4']\n",
        )
        r = self.p.run(
            "import warnings\nwarnings.simplefilter('error')\n"
            "import plebe\nplebe.patch()\nimport sitelib\nprint(sitelib.vers())\n"
        )
        self.assertEqual(self.ok(r), "3.2.0")

    def test_requirement_with_a_marker_that_plebe_lacks_warns_and_falls_through(
        self,
    ):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\n"
            "dependencies=['nosuchlib>=1; sys_platform == \"win32\"']\n",
        )
        out = self.ok(
            self.p.run(
                "import warnings\n"
                "import plebe\n"
                "with warnings.catch_warnings(record=True) as w:\n"
                "    warnings.simplefilter('always')\n"
                "    plebe.patch()\n"
                "print(len(w), 'nosuchlib>=1' in str(w[0].message), 'conditional' in str(w[0].message))\n"
            )
        )
        self.assertEqual(out, "1 True True")

    def test_requirement_with_a_marker_is_still_resolved_from_plebe(self):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\n"
            "dependencies=['deptest>=1,<2; python_version >= \"3.8\"']\n",
        )
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\nimport deptest\nprint(deptest.vers())\n"
            )
        )
        self.assertEqual(out, "1.0.0")

    def test_marker_requirement_warns_the_same_in_both_noraise_modes(self):
        self.p.site_dist("sitelib", "2.1.9")
        self.p.file(
            "requirements.txt", 'sitelib>=3,<4; python_version >= "3.8"\n'
        )
        out = self.ok(
            self.p.run(
                "import warnings\n"
                "import plebe\n"
                "with warnings.catch_warnings(record=True) as w:\n"
                "    warnings.simplefilter('always')\n"
                "    plebe.patch()\n"
                "    plebe.patch(noraise=True)\n"
                "print(len(w), {'2.1.9' in str(m.message) for m in w})\n"
            )
        )
        self.assertEqual(out, "2 {True}")

    def test_noraise_warns_and_falls_through(self):
        self.p.site_dist("sitelib", "2.1.9")
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\ndependencies=['sitelib>=3,<4']\n",
        )
        out = self.ok(
            self.p.run(
                "import warnings\n"
                "import plebe\n"
                "with warnings.catch_warnings(record=True) as w:\n"
                "    warnings.simplefilter('always')\n"
                "    plebe.patch(noraise=True)\n"
                "import sitelib\n"
                "print(len(w), sitelib.vers(), 'sitelib>=3,<4' in str(w[0].message), '2.1.9' in str(w[0].message))\n"
            )
        )
        self.assertEqual(out, "1 2.1.9 True True")

    def test_noraise_defaults_to_false(self):
        out = self.ok(
            self.p.run(
                "import inspect, plebe\n"
                "print(inspect.signature(plebe.patch).parameters['noraise'].default)\n"
            )
        )
        self.assertEqual(out, "False")

    def test_compatible_release_specifier_end_to_end(self):
        self.p.file(
            "pyproject.toml",
            "[project]\nname='app'\nversion='0'\ndependencies=['deptest~=1.0']\n",
        )
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\nimport deptest\nprint(deptest.vers())\n"
            )
        )
        self.assertEqual(out, "1.0.0")

    def test_wildcard_specifier_end_to_end(self):
        self.p.file("requirements.txt", "deptest==2.*\n")
        out = self.ok(
            self.p.run(
                "import plebe\nplebe.patch()\nimport deptest\nprint(deptest.vers())\n"
            )
        )
        self.assertEqual(out, "2.0.0")


class AliasTest(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.p = Project(Path(self._tmp.name))
        for v in ("1.0.0", "1.2.0"):
            self.p.lib(
                "pkgx",
                v,
                "from pkgx.inner import Thing\nfrom . import inner as rel_inner\n",
            )
            (self.p.root / ".plebe" / "pkgx" / v / "inner.py").write_text(
                "class Thing:\n    pass\n"
            )

    def run_ok(self, code):
        r = self.p.run(code)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_every_spelling_is_the_same_module_object(self):
        out = self.run_ok(
            "import plebe, pkgx, pkgx__1, pkgx__1_2_0\n"
            "print(pkgx is pkgx__1 is pkgx__1_2_0)\n"
        )
        self.assertEqual(out, "True")

    def test_submodules_are_not_duplicated_across_spellings(self):
        out = self.run_ok(
            "import plebe\n"
            "import pkgx__1.inner as a\n"
            "import pkgx__1_2_0.inner as b\n"
            "print(a is b)\n"
        )
        self.assertEqual(out, "True")

    def test_relative_and_absolute_imports_inside_a_package_agree(self):
        out = self.run_ok(
            "import plebe, pkgx__1\n"
            "print(pkgx__1.Thing is pkgx__1.rel_inner.Thing)\n"
        )
        self.assertEqual(out, "True")

    def test_an_alias_import_leaves_the_real_module_spec_alone(self):
        out = self.run_ok(
            "import plebe, pkgx\n"
            "print(pkgx.__spec__.name, pkgx.__spec__.origin is not None)\n"
        )
        self.assertEqual(out, "pkgx__1_2_0 True")

    def test_bundled_files_are_still_found_through_an_alias(self):
        out = self.run_ok(
            "import plebe, pkgx, importlib.resources as r\n"
            "files = getattr(r, 'files', None)  # 3.9+\n"
            "print(files(pkgx).joinpath('inner.py').is_file() if files else r.is_resource(pkgx, 'inner.py'))\n"
        )
        self.assertEqual(out, "True")

    def test_a_malformed_version_in_a_name_is_just_not_found(self):
        r = self.p.run("import plebe\nimport pkgx__foo\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ModuleNotFoundError", r.stderr)
        self.assertNotIn("ValueError", r.stderr)

    def test_an_older_version_stays_separate(self):
        out = self.run_ok(
            "import plebe, pkgx__1_0_0, pkgx__1_2_0\n"
            "print(pkgx__1_0_0 is pkgx__1_2_0, pkgx__1_0_0.Thing is pkgx__1_2_0.Thing)\n"
        )
        self.assertEqual(out, "False False")


class HardeningTest(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.p = Project(Path(self._tmp.name))

    def manifest(self, *deps):
        listed = ", ".join(repr(d) for d in deps)
        self.p.file(
            "pyproject.toml",
            f"[project]\nname='app'\nversion='0'\ndependencies=[{listed}]\n",
        )

    def run_ok(self, code):
        r = self.p.run(code)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_a_requirement_site_packages_satisfies_is_not_served_from_plebe(
        self,
    ):
        self.p.lib(
            "sitelib", "2.0.0", 'def vers():\n    return "plebe 2.0.0"\n'
        )
        self.p.site_dist("sitelib", "3.2.0")
        self.manifest("sitelib>=3,<4")
        out = self.run_ok(
            "import plebe\nplebe.patch()\nimport sitelib\nprint(sitelib.vers())\n"
        )
        self.assertEqual(out, "3.2.0")

    def test_a_noraise_fall_through_is_not_served_from_plebe_either(self):
        self.p.lib(
            "sitelib", "1.0.0", 'def vers():\n    return "plebe 1.0.0"\n'
        )
        self.p.site_dist("sitelib", "2.1.9")
        self.manifest("sitelib>=3,<4")
        out = self.run_ok(
            "import warnings\nimport plebe\n"
            "with warnings.catch_warnings():\n"
            "    warnings.simplefilter('ignore')\n"
            "    plebe.patch(noraise=True)\n"
            "import sitelib\nprint(sitelib.vers())\n"
        )
        self.assertEqual(out, "2.1.9")

    def test_an_explicit_versioned_import_still_reaches_plebe(self):
        self.p.lib(
            "sitelib", "2.0.0", 'def vers():\n    return "plebe 2.0.0"\n'
        )
        self.p.site_dist("sitelib", "3.2.0")
        self.manifest("sitelib>=3,<4")
        out = self.run_ok(
            "import plebe\nplebe.patch()\nimport sitelib__2_0_0\nprint(sitelib__2_0_0.vers())\n"
        )
        self.assertEqual(out, "plebe 2.0.0")

    def test_a_pyproject_with_no_project_table_is_called_out(self):
        self.p.file("pyproject.toml", "[tool.poetry]\nname='app'\n")
        out = self.run_ok(
            "import warnings\nimport plebe\n"
            "with warnings.catch_warnings(record=True) as w:\n"
            "    warnings.simplefilter('always')\n"
            "    plebe.patch()\n"
            "print(len(w), 'pyproject.toml' in str(w[0].message))\n"
        )
        self.assertEqual(out, "1 True")

    def test_a_stdlib_name_in_plebe_does_not_replace_the_stdlib(self):
        self.p.lib("colorsys", "9.9.9", "FAKE = True\n")
        out = self.run_ok(
            "import plebe, colorsys\nprint(hasattr(colorsys, 'FAKE'), colorsys.__name__)\n"
        )
        self.assertEqual(out, "False colorsys")

    def test_a_stdlib_name_can_still_be_asked_for_by_version(self):
        self.p.lib("colorsys", "9.9.9", "FAKE = True\n")
        out = self.run_ok(
            "import plebe, colorsys__9_9_9\nprint(colorsys__9_9_9.FAKE)\n"
        )
        self.assertEqual(out, "True")

    def test_directories_that_are_not_versions_are_ignored(self):
        self.p.lib("foo", "1.0.0", 'def vers():\n    return "1.0.0"\n')
        for stray in (
            "foo/tmpabc123",
            "foo/.1.0.0.partial-9",
            ".hidden/1.0.0",
        ):
            d = self.p.root / ".plebe" / stray
            d.mkdir(parents=True)
            (d / "__init__.py").write_text(
                "raise RuntimeError('loaded a stray')\n"
            )
        self.assertEqual(
            self.run_ok("import plebe, foo\nprint(foo.vers())\n"), "1.0.0"
        )

    def test_a_direct_url_requirement_warns_instead_of_crashing(self):
        for v in ("1.0.0", "2.0.0"):
            self.p.lib("deptest", v, f'def vers():\n    return "{v}"\n')
        self.manifest(
            "deptest @ https://example.com/deptest-1.0.0-py3-none-any.whl"
        )
        out = self.run_ok(
            "import warnings\nimport plebe\n"
            "with warnings.catch_warnings(record=True) as w:\n"
            "    warnings.simplefilter('always')\n"
            "    plebe.patch()\n"
            "import deptest\n"
            "print(len(w), 'URL' in str(w[0].message), deptest.vers())\n"
        )
        self.assertEqual(out, "1 True 2.0.0")

    def test_a_direct_url_dependency_inside_a_library_does_not_crash(self):
        self.p.lib("tiny", "1.0.0", "x = 1\n")
        self.p.lib(
            "user",
            "1.0.0",
            "import tiny\n",
            deps=["tiny @ https://example.com/tiny.whl"],
        )
        self.assertEqual(
            self.run_ok("import plebe, user\nprint('ok')\n"), "ok"
        )

    def test_importing_plebe_alone_does_not_touch_builtins(self):
        out = self.run_ok(
            "import builtins\nbefore = builtins.__import__\n"
            "import plebe\nprint(builtins.__import__ is before)\n"
        )
        self.assertEqual(out, "True")

    def test_loading_a_library_from_plebe_installs_it(self):
        self.p.lib("blib", "1.0.0", "x = 1\n")
        out = self.run_ok(
            "import builtins\nbefore = builtins.__import__\n"
            "import plebe, blib\nprint(builtins.__import__ is before)\n"
        )
        self.assertEqual(out, "False")

    def test_builtins_added_after_a_library_loads_are_visible_to_it(self):
        self.p.lib("blib", "1.0.0", "def get():\n    return LATE_BUILTIN\n")
        out = self.run_ok(
            "import builtins, plebe, blib\nbuiltins.LATE_BUILTIN = 5\nprint(blib.get())\n"
        )
        self.assertEqual(out, "5")

    def test_builtins_replaced_after_a_library_loads_are_visible_to_it(self):
        self.p.lib("blib", "1.0.0", "def opener():\n    return open\n")
        out = self.run_ok(
            "import builtins, plebe, blib\n"
            "marker = object()\nbuiltins.open = marker\n"
            "print(blib.opener() is marker)\n"
        )
        self.assertEqual(out, "True")

    def test_a_missing_builtin_is_still_a_name_error(self):
        self.p.lib("blib", "1.0.0", "def get():\n    return NOT_A_BUILTIN\n")
        r = self.p.run("import plebe, blib\nblib.get()\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NameError", r.stderr)

    def test_scoped_imports_still_work_with_live_builtins(self):
        self.p.lib("depb", "1.0.0", 'def vers():\n    return "1.0.0"\n')
        self.p.lib("depb", "2.0.0", 'def vers():\n    return "2.0.0"\n')
        self.p.lib(
            "usesb",
            "1.0.0",
            "import depb\ndef v():\n    return depb.vers()\n",
            deps=["depb==1.0.0"],
        )
        out = self.run_ok("import plebe, usesb\nprint(usesb.v())\n")
        self.assertEqual(out, "1.0.0")


class SpecifierTest(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.p = Project(Path(self._tmp.name))

    def install(self, *versions):
        for v in versions:
            self.p.lib("vlib", v, f"def vers():\n    return {v!r}\n")

    def resolve(self, spec):
        self.p.file("requirements.txt", f"vlib{spec}\n")
        return self.p.run(
            "import plebe\nplebe.patch()\nimport vlib\nprint(vlib.vers())\n"
        )

    def picks(self, spec):
        r = self.resolve(spec)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def imports(self, module):
        r = self.p.run(
            f"import plebe\nimport {module} as m\nprint(m.vers())\n"
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_compatible_release(self):
        self.install("1.3.9", "1.4.0", "1.4.2", "1.9", "2.0")
        self.assertEqual(self.picks("~=1.4"), "1.9")
        self.assertEqual(self.picks("~=1.4.0"), "1.4.2")
        self.assertEqual(self.picks("~=1.4.2"), "1.4.2")

    def test_wildcards(self):
        self.install("1.4.2", "1.9", "2.0")
        self.assertEqual(self.picks("==1.*"), "1.9")
        self.assertEqual(self.picks("==1.4.*"), "1.4.2")
        self.assertEqual(self.picks("!=1.*"), "2.0")

    def test_trailing_zeros_do_not_matter(self):
        self.install("1.0.0", "2.0.0")
        self.assertEqual(self.picks("==1.0"), "1.0.0")

    def test_clauses_combine_with_and(self):
        self.install("1.3", "1.4", "1.5", "2.0")
        self.assertEqual(self.picks(">=1.0,<2.0"), "1.5")
        self.assertEqual(self.picks(">=1.0,<2.0,!=1.5"), "1.4")

    def test_prerelease_and_post_ordering(self):
        self.install(
            "3.0.0.dev1",
            "3.0.0a1",
            "3.0.0b1",
            "3.0.0rc1",
            "3.0.0rc2",
            "3.0.0rc10",
            "3.0.0",
            "3.0.0.post1",
        )
        self.assertEqual(self.picks(""), "3.0.0.post1")
        self.assertEqual(self.picks("<3.0.0.post1"), "3.0.0")
        self.assertEqual(self.picks("<3.0.0"), "3.0.0rc10")
        self.assertEqual(self.picks("<3.0.0rc10"), "3.0.0rc2")
        self.assertEqual(self.picks("<3.0.0b1"), "3.0.0a1")
        self.assertEqual(self.picks("<3.0.0a1"), "3.0.0.dev1")
        self.assertEqual(self.picks(">=3.0.0rc1,<3.0.0rc2"), "3.0.0rc1")

    def test_no_installed_version_satisfies(self):
        self.install("1.0.0")
        r = self.resolve(">=2")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("vlib>=2", r.stderr)

    def test_unsupported_specifiers_are_a_clear_error(self):
        self.install("1.0.0")
        for spec in ("~~1.0", "~=1"):
            with self.subTest(spec=spec):
                r = self.resolve(spec)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("unsupported version specifier", r.stderr)

    def test_versioned_imports_choose_by_prefix(self):
        self.install("1.3.9", "1.4.0", "1.4.2", "2.0.0")
        self.assertEqual(self.imports("vlib"), "2.0.0")
        self.assertEqual(self.imports("vlib__1"), "1.4.2")
        self.assertEqual(self.imports("vlib__1_4"), "1.4.2")
        self.assertEqual(self.imports("vlib__1_3"), "1.3.9")
        self.assertEqual(self.imports("vlib__1_4_0"), "1.4.0")


if __name__ == "__main__":
    unittest.main()

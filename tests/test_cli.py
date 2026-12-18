import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
import zipfile
from pathlib import Path

PLEBE_DIR = Path(__file__).resolve().parent.parent


def make_wheel(into, dist, version, files, requires=()):
    base = f"{dist.replace('-', '_')}-{version}"
    info = f"{base}.dist-info"
    metadata = f"Metadata-Version: 2.1\nName: {dist}\nVersion: {version}\n"
    metadata += "".join(f"Requires-Dist: {r}\n" for r in requires)
    contents = {
        **{path: textwrap.dedent(text) for path, text in files.items()},
        f"{info}/METADATA": metadata,
        f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = "".join(f"{path},,\n" for path in contents) + f"{info}/RECORD,,\n"
    contents[f"{info}/RECORD"] = record
    with zipfile.ZipFile(Path(into) / f"{base}-py3-none-any.whl", "w") as zf:
        for path, text in contents.items():
            zf.writestr(path, text)


BACKEND = """
import zipfile
from pathlib import Path

NAME, VERSION = {name!r}, {version!r}
INFO = f"{{NAME}}-{{VERSION}}.dist-info"
METADATA = f"Metadata-Version: 2.1\\nName: {{NAME}}\\nVersion: {{VERSION}}\\n"


def get_requires_for_build_wheel(config_settings=None):
    return []


def prepare_metadata_for_build_wheel(metadata_directory, config_settings=None):
    d = Path(metadata_directory) / INFO
    d.mkdir()
    (d / "METADATA").write_text(METADATA)
    return INFO


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    name = f"{{NAME}}-{{VERSION}}-py3-none-any.whl"
    with zipfile.ZipFile(Path(wheel_directory) / name, "w") as zf:
        zf.writestr(f"{{NAME}}.py", {source!r})
        zf.writestr(f"{{INFO}}/METADATA", METADATA)
        zf.writestr(f"{{INFO}}/WHEEL", "Wheel-Version: 1.0\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n")
        zf.writestr(f"{{INFO}}/RECORD", f"{{NAME}}.py,,\\n{{INFO}}/RECORD,,\\n")
    return name
"""


def make_sdist(into, dist, version, source):
    import io
    import tarfile

    files = {
        "pyproject.toml": "[build-system]\nrequires = []\nbuild-backend = 'backend'\nbackend-path = ['.']\n",
        "backend.py": BACKEND.format(
            name=dist, version=version, source=source
        ),
        "PKG-INFO": f"Metadata-Version: 2.1\nName: {dist}\nVersion: {version}\n",
    }
    root = f"{dist}-{version}"
    with tarfile.open(Path(into) / f"{root}.tar.gz", "w:gz") as tf:
        for path, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"{root}/{path}")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


class CliTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "project"
        self.wheels = Path(self._tmp.name) / "wheels"
        self.root.mkdir()
        self.wheels.mkdir()
        w = self.wheels
        for v in ("2.0.0", "3.0.0"):
            make_wheel(
                w,
                "graphql-core",
                v,
                {"graphql/__init__.py": f"def version():\n    return {v!r}\n"},
            )
        for v, core in (
            ("2.0.0", ">=2,<3"),
            ("2.1.0", ">=2,<3"),
            ("3.0.0", ">=3,<4"),
        ):
            make_wheel(
                w,
                "grapheney",
                v,
                {
                    "grapheney/__init__.py": f"from graphql import version\ndef gver():\n    return version()\ndef vers():\n    return {v!r}\n"
                },
                requires=[
                    f"graphql-core ({core})",
                    "pytest ; extra == 'test'",
                ],
            )
        make_wheel(
            w,
            "tinymod",
            "1.0.0",
            {"tinymod.py": "def vers():\n    return '1.0.0'\n"},
        )

    def plebe(self, *args, pip=True):
        env = dict(os.environ, PYTHONPATH=str(PLEBE_DIR))
        extra = (
            ["--", "--no-index", "--find-links", str(self.wheels)]
            if pip
            else []
        )
        return subprocess.run(
            [sys.executable, "-m", "plebe", *args, *extra],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def python(self, code):
        env = dict(os.environ, PYTHONPATH=str(PLEBE_DIR))
        r = subprocess.run(
            [sys.executable, "-c", textwrap.dedent(code)],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def ok(self, *args, **kw):
        r = self.plebe(*args, **kw)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def installed(self):
        base = self.root / ".plebe"
        return (
            sorted(
                f"{d.name}/{v.name}"
                for d in base.iterdir()
                for v in d.iterdir()
            )
            if base.exists()
            else []
        )

    def test_a_bare_major_means_the_newest_of_that_major(self):
        out = self.ok("install", "grapheney=2", "--dry-run")
        self.assertIn("would install grapheney 2.1.0", out)
        self.assertIn("would install graphql-core 2.0.0", out)
        self.assertNotIn("3.0.0", out)

    def test_a_prefix_two_numbers_long(self):
        self.assertIn(
            "would install grapheney 2.0.0",
            self.ok("install", "grapheney=2.0", "--dry-run"),
        )

    def test_three_numbers_is_exact(self):
        self.assertIn(
            "would install grapheney 2.1.0",
            self.ok("install", "grapheney=2.1.0", "--dry-run"),
        )

    def test_pip_style_requirements_pass_through(self):
        self.assertIn(
            "would install grapheney 2.1.0",
            self.ok("install", "grapheney>=2,<3", "--dry-run"),
        )
        self.assertIn(
            "would install grapheney 3.0.0",
            self.ok("install", "grapheney", "--dry-run"),
        )

    def test_the_install_word_is_optional(self):
        self.assertIn(
            "would install tinymod 1.0.0", self.ok("tinymod", "--dry-run")
        )

    def test_dry_run_installs_nothing(self):
        self.ok("install", "grapheney=2", "--dry-run")
        self.assertEqual(self.installed(), [])

    def test_installs_the_package_and_its_whole_dependency_tree(self):
        out = self.ok("install", "grapheney=2")
        self.assertIn("installed grapheney 2.1.0", out)
        self.assertIn("installed graphql-core 2.0.0", out)
        self.assertEqual(
            self.installed(), ["grapheney/2.1.0", "graphql-core/2.0.0"]
        )

    def test_each_package_pins_the_versions_it_was_installed_with(self):
        self.ok("install", "grapheney=2")
        text = (
            self.root / ".plebe/grapheney/2.1.0/pyproject.toml"
        ).read_text()
        self.assertIn('"graphql-core==2.0.0"', text)
        self.assertNotIn("pytest", text)

    def test_a_second_install_skips_what_is_already_there(self):
        self.ok("install", "grapheney=2")
        out = self.ok("install", "grapheney=2")
        self.assertIn("already installed grapheney 2.1.0", out)
        self.assertNotIn("\ninstalled", "\n" + out)

    def test_nothing_is_left_beside_an_installed_version(self):
        self.ok("install", "grapheney=2")
        for dist in (self.root / ".plebe").iterdir():
            self.assertEqual(
                [c.name for c in dist.iterdir()],
                sorted(
                    c.name
                    for c in dist.iterdir()
                    if not c.name.startswith(".")
                ),
            )

    def test_building_happens_outside_plebe_so_a_crash_cannot_leave_junk(self):
        r = subprocess.run(
            [
                sys.executable,
                "-c",
                "import os, plebe.cli as c, tempfile\n"
                "from pathlib import Path\n"
                "def under(p, root):\n"
                "    p, root = str(Path(p).resolve()), str(Path(root).resolve())\n"
                "    return os.path.commonpath([p, root]) == root\n"
                "seen = []\n"
                "def fake_pip(*args):\n"
                "    seen.append(args[args.index('--target') + 1] if '--target' in args else None)\n"
                "    raise c.Error('stop')\n"
                "c.pip = fake_pip\n"
                "item = {'metadata': {'name': 'x', 'version': '1'}, 'source': False}\n"
                "try:\n"
                "    c.install_one(item, {}, [])\n"
                "except c.Error:\n"
                "    pass\n"
                "print(under(seen[0], '.plebe'), under(seen[0], tempfile.gettempdir()))\n",
            ],
            cwd=self.root,
            env=dict(os.environ, PYTHONPATH=str(PLEBE_DIR)),
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "False True")

    def test_no_scripts_directory_is_left_behind(self):
        self.ok("install", "tinymod")
        self.assertFalse((self.root / ".plebe/tinymod/1.0.0/bin").exists())

    def test_two_majors_coexist_each_with_its_own_dependency(self):
        self.ok("install", "grapheney=2")
        self.ok("install", "grapheney=3")
        self.assertEqual(
            self.installed(),
            [
                "grapheney/2.1.0",
                "grapheney/3.0.0",
                "graphql-core/2.0.0",
                "graphql-core/3.0.0",
            ],
        )
        out = self.python("""
            import plebe
            import grapheney__2, grapheney__3
            print(grapheney__2.vers(), grapheney__2.gver(), grapheney__3.vers(), grapheney__3.gver())
        """)
        self.assertEqual(out, "2.1.0 2.0.0 3.0.0 3.0.0")

    def test_a_single_file_module_can_be_imported(self):
        self.ok("install", "tinymod")
        self.assertEqual(
            self.python(
                "import plebe, tinymod__1_0_0\nprint(tinymod__1_0_0.vers())\n"
            ),
            "1.0.0",
        )

    def test_patch_pins_an_installed_package_from_the_manifest(self):
        self.ok("install", "grapheney=2")
        self.ok("install", "grapheney=3")
        (self.root / "pyproject.toml").write_text(
            "[project]\nname='app'\nversion='0'\ndependencies=['grapheney>=3,<4']\n"
        )
        (self.root / "main.py").write_text(
            "import plebe\nplebe.patch()\nimport grapheney\nprint(grapheney.vers(), grapheney.gver())\n"
        )
        r = subprocess.run(
            [sys.executable, "main.py"],
            cwd=self.root,
            capture_output=True,
            text=True,
            env=dict(os.environ, PYTHONPATH=str(PLEBE_DIR)),
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "3.0.0 3.0.0")

    def test_a_package_with_compiled_modules_is_refused_and_nothing_is_left_behind(
        self,
    ):
        make_wheel(
            self.wheels,
            "fastmod",
            "1.0.0",
            {
                "fastmod/__init__.py": "",
                "fastmod/_speed.cpython-312-x86_64-linux-gnu.so": "x",
            },
        )
        r = self.plebe("install", "fastmod")
        self.assertEqual(r.returncode, 1)
        self.assertIn("compiled modules", r.stderr)
        self.assertEqual(self.installed(), [])

    def test_an_unsatisfiable_requirement_fails_with_pips_message(self):
        r = self.plebe("install", "grapheney=9")
        self.assertEqual(r.returncode, 1)
        self.assertIn("plebe:", r.stderr)
        self.assertEqual(self.installed(), [])

    def test_a_source_only_dependency_is_built_by_default_and_says_so(self):
        make_wheel(
            self.wheels,
            "needssrc",
            "1.0.0",
            {"needssrc.py": ""},
            requires=["srcmod"],
        )
        make_sdist(
            self.wheels, "srcmod", "1.0.0", "def vers():\n    return 'built'\n"
        )
        out = self.ok("install", "needssrc")
        self.assertIn("building srcmod 1.0.0 from source", out)
        self.assertNotIn("building needssrc", out)
        self.assertEqual(self.installed(), ["needssrc/1.0.0", "srcmod/1.0.0"])
        self.assertTrue(
            (self.root / ".plebe/srcmod/1.0.0/srcmod.py").is_file()
        )
        self.assertIn(
            '"srcmod==1.0.0"',
            (self.root / ".plebe/needssrc/1.0.0/pyproject.toml").read_text(),
        )
        self.assertEqual(
            self.python(
                "import plebe, srcmod__1_0_0\nprint(srcmod__1_0_0.vers())\n"
            ),
            "built",
        )

    def test_dry_run_marks_what_would_be_built_from_source(self):
        make_wheel(
            self.wheels,
            "needssrc",
            "1.0.0",
            {"needssrc.py": ""},
            requires=["srcmod"],
        )
        make_sdist(self.wheels, "srcmod", "1.0.0", "")
        out = self.ok("install", "needssrc", "--dry-run")
        self.assertIn("would install srcmod 1.0.0 (from source)", out)
        self.assertIn("would install needssrc 1.0.0\n", out)
        self.assertEqual(self.installed(), [])

    def test_wheels_only_refuses_to_build_anything(self):
        make_wheel(
            self.wheels,
            "needssrc",
            "1.0.0",
            {"needssrc.py": ""},
            requires=["srcmod"],
        )
        make_sdist(self.wheels, "srcmod", "1.0.0", "")
        r = self.plebe("install", "needssrc", "--wheels-only")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--wheels-only", r.stderr)
        self.assertEqual(self.installed(), [])

    def test_no_source_is_built_when_wheels_are_enough(self):
        out = self.ok("install", "grapheney=2")
        self.assertNotIn("building", out)

    def test_an_older_wheel_beats_a_newer_source_only_release(self):
        make_wheel(self.wheels, "oldnew", "1.0.0", {"oldnew.py": ""})
        make_sdist(self.wheels, "oldnew", "2.0.0", "")
        out = self.ok("install", "oldnew")
        self.assertIn("installed oldnew 1.0.0", out)
        self.assertNotIn("building", out)

    def test_pinning_the_source_only_release_builds_it(self):
        make_wheel(self.wheels, "oldnew", "1.0.0", {"oldnew.py": ""})
        make_sdist(self.wheels, "oldnew", "2.0.0", "")
        out = self.ok("install", "oldnew==2.0.0")
        self.assertIn("building oldnew 2.0.0 from source", out)

    def test_an_existing_install_with_different_pins_is_called_out(self):
        make_wheel(
            self.wheels, "foof", "1.0.0", {"foof.py": ""}, requires=["barf"]
        )
        for v in ("1.2.0", "1.3.0"):
            make_wheel(self.wheels, "barf", v, {"barf.py": ""})
        self.ok("install", "foof", "barf==1.2.0")
        r = self.plebe("install", "foof", "barf==1.3.0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("already installed foof 1.0.0", r.stdout)
        self.assertIn("barf==1.2.0", r.stderr)
        self.assertIn("barf==1.3.0", r.stderr)

    def test_an_existing_install_with_the_same_pins_is_quiet(self):
        make_wheel(
            self.wheels, "foof", "1.0.0", {"foof.py": ""}, requires=["barf"]
        )
        make_wheel(self.wheels, "barf", "1.2.0", {"barf.py": ""})
        self.ok("install", "foof")
        r = self.plebe("install", "foof")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")

    def test_no_arguments_prints_usage(self):
        r = self.plebe(pip=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("usage: plebe", r.stdout)


if __name__ == "__main__":
    unittest.main()

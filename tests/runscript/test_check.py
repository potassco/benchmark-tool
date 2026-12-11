"""
Tests for runscript validation.
"""

import os
import shutil
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import TestCase, mock

from benchmarktool.runscript.check import check_runscript

DEFAULT_TEMPLATE = (
    Path(__file__).resolve().parents[2] / "src" / "benchmarktool" / "init" / "templates" / "seq-generic.sh"
)


# pylint: disable=too-many-public-methods
class TestCheck(TestCase):
    """
    Test cases for runscript validation.
    """

    def setUp(self):
        """
        Set up a temporary directory with some initial files.
        """
        temp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, temp)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(temp)
        self.write("templates/run.sh", '"{root}/programs/runlim" "{root}/programs/{solver}" {files} {encodings}')
        self.write("programs/runlim", "")
        self.write("programs/solver-v1", "")
        self.write("benchmarks/a.lp", "a.")
        self.write("encoding.lp", "b.")
        self.write("runscript.xml", self.runscript())

    def write(self, name, content):
        """
        Write content to a file, creating parent directories if necessary.

        Attributes:
            name (str): The file path to write to.
            content (str): The content to write.
        """
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755)

    @staticmethod
    def runscript(benchmark=None, measures="clasp", job=None, setting=""):
        """
        Generate a default runscript XML content.

        Attributes:
            benchmark (str): Benchmark XML content to include.
            measures (str): Measures for the system.
            job (str): Job XML content to include.
            setting (str): Additional attributes for the setting element.
        """
        if benchmark is None:
            benchmark = '<files path="benchmarks"><add file="a.lp"/><encoding file="encoding.lp"/></files>'
        if job is None:
            job = '<seqjob name="job" timeout="10" runs="1" parallel="1"/>'
        return f"""<runscript output="output">
            <machine name="m" cpu="cpu" memory="1"/>
            <config name="cfg" template="templates/run.sh"/>
            <system name="solver" version="v1" config="cfg" measures="{measures}">
                <setting name="s" {setting}/>
            </system>
            {job}
            <benchmark name="b">{benchmark}</benchmark>
            <project name="p" job="job"><runspec machine="m" system="solver"
                version="v1" setting="s" benchmark="b"/></project>
        </runscript>"""

    def check(self):
        """
        Checker call.
        """
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = check_runscript("runscript.xml")
        return result, stdout.getvalue(), stderr.getvalue()

    def test_valid_without_writing_output(self):
        """
        Test that a valid runscript passes without generating output.
        """
        result, stdout, stderr = self.check()
        self.assertTrue(result, stderr)
        self.assertIn("Preflight check passed", stdout)
        self.assertFalse(Path("output").exists())

    def test_default_template(self):
        """
        Test the bundled default run template and its input helper.
        """
        self.write("templates/run.sh", DEFAULT_TEMPLATE.read_text(encoding="utf-8"))
        self.write("programs/gcat.sh", "")
        result, _, stderr = self.check()
        self.assertTrue(result, stderr)
        Path("programs/gcat.sh").unlink()
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("gcat.sh", stderr)

    def test_reports_multiple_missing_resources_and_bad_template(self):
        """
        Test that all missing resources and template errors are reported together.
        """
        Path("programs/runlim").unlink()
        Path("programs/solver-v1").unlink()
        Path("encoding.lp").unlink()
        self.write("templates/run.sh", '"{root}/programs/runlim" "{solver}" {unknown}')
        self.write(
            "runscript.xml",
            self.runscript(
                '<files path="benchmarks"><add file="a.lp"/><add file="missing.lp"/>'
                '<encoding file="encoding.lp"/></files>',
                measures="not_installed",
            ),
        )
        result, _, stderr = self.check()
        self.assertFalse(result)
        for expected in ("runlim", "solver-v1", "encoding.lp", "missing.lp", "unknown", "not_installed"):
            self.assertIn(expected, stderr)
        self.assertFalse(Path("output").exists())

    def test_spec_missing_and_no_matching_instances_fail(self):
        """
        Test a missing spec directory and a benchmark without instances.
        """
        self.write("runscript.xml", self.runscript('<spec path="missing"/>'))
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("spec directory 'missing'", stderr)
        self.assertIn("no usable instances", stderr)

    def test_existing_spec_directory_without_spec_file_fails(self):
        """
        Test a spec directory that contains no spec.xml.
        """
        self.write("runscript.xml", self.runscript('<spec path="benchmarks"/>'))
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("No spec.xml found", stderr)

    def test_existing_nested_spec_is_discovered(self):
        """
        Test that spec.xml files in subdirectories are found.
        """
        self.write("benchmarks/nested/spec.xml", '<spec><class name="c"><instance file="c.lp"/></class></spec>')
        self.write("benchmarks/nested/c.lp", "c.")
        self.write("runscript.xml", self.runscript('<spec path="benchmarks"/>'))
        result, _, stderr = self.check()
        self.assertTrue(result, stderr)

    def test_spec_scan_error_is_reported(self):
        """
        Test that errors while scanning a spec directory are reported.
        """

        def walk(*_, onerror=None):
            if onerror is not None:
                onerror(PermissionError("permission denied"))
            return iter(())

        self.write("runscript.xml", self.runscript('<spec path="benchmarks"/>'))
        with mock.patch("benchmarktool.runscript.check.os.walk", side_effect=walk):
            result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("Cannot scan benchmark spec directory 'benchmarks': permission denied", stderr)

    def test_folder_inputs_and_missing_directory(self):
        """
        Test folder benchmarks with ignored entries and a missing folder.
        """
        self.write("benchmarks/sub/b.lp", "b.")
        self.write("benchmarks/ignored/no_extension", "")
        self.write(
            "runscript.xml",
            self.runscript('<folder path="benchmarks"><ignore prefix="ignored"/></folder>'),
        )
        result, _, stderr = self.check()
        self.assertTrue(result, stderr)
        self.write("runscript.xml", self.runscript('<folder path="missing"/>'))
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("directory 'missing' not found", stderr)

    def test_shared_resources_are_checked_once(self):
        """
        Test that resources shared between projects are reported only once.
        """
        self.write("resultparsers/custom.py", "def parse(): pass\n")
        Path("programs/solver-v1").unlink()
        xml = self.runscript(measures="custom")
        project = xml[xml.index('<project name="p"') : xml.index("</project>") + len("</project>")]
        self.write(
            "runscript.xml", xml.replace("</runscript>", project.replace('name="p"', 'name="q"') + "</runscript>")
        )
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertEqual(stderr.count("System 'solver-v1' executable"), 1)
        self.assertEqual(stderr.count("was not imported"), 1)

    def test_missing_parser_name_and_unknown_setting(self):
        """
        Test an empty result parser name and a reference to an undefined setting.
        """
        self.write("runscript.xml", self.runscript(measures=""))
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("Result parser name is empty", stderr)

        self.write("runscript.xml", self.runscript().replace('setting="s" benchmark=', 'setting="unknown" benchmark='))
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("Cannot resolve runscript 'runscript.xml': 'unknown'", stderr)

    def test_no_project_and_skipped_instance_diagnostics(self):
        """
        Test a runscript without projects and instances skipped during parsing.
        """
        xml = self.runscript()
        project = xml[xml.index('<project name="p"') : xml.index("</project>") + len("</project>")]
        self.write("runscript.xml", xml.replace(project, ""))
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("Runscript has no projects", stderr)
        self.assertIn("WARNING: No project defined", stderr)

        self.write(
            "runscript.xml",
            self.runscript('<files path="benchmarks"><add file="a.lp"/><add file="no_extension"/></files>'),
        )
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("ERROR: *** WARNING: skipping invalid file name", stderr)

    def test_custom_parser_is_not_executed(self):
        """
        Test that custom result parsers are compiled but not executed.
        """
        self.write("resultparsers/custom.py", "raise RuntimeError('must not execute')\n")
        self.write("runscript.xml", self.runscript(measures="custom"))
        result, _, stderr = self.check()
        self.assertTrue(result, stderr)
        self.assertIn("not imported", stderr)
        self.write("resultparsers/custom.py", "def parse(:\n")
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("Cannot compile result parser", stderr)

    def test_distributed_template_checked_only_for_distributed_jobs(self):
        """
        Test missing and invalid templates for distributed jobs.
        """
        job = '<distjob name="job" timeout="10" runs="1" script_mode="multi" walltime="30" cpt="1"/>'
        self.write("runscript.xml", self.runscript(job=job, setting='dist_template="templates/dist.sh"'))
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertEqual(sum("dist.sh" in line for line in stderr.splitlines()), 1, stderr)
        self.assertIn("Cannot read distributed template 'templates/dist.sh'", stderr)
        self.write("templates/dist.sh", "{jobs} {bad}")
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("Invalid distributed template", stderr)

    def test_invalid_runscript_reports_error(self):
        """
        Test that a runscript violating the schema exits with an error.
        """
        self.write("runscript.xml", self.runscript().replace('config="cfg"', 'config="missing"'))
        with self.assertRaises(SystemExit) as exc:
            self.check()
        self.assertIn("configRef", str(exc.exception))

    def test_non_executable_solver(self):
        """
        Test a solver without execute permission.
        """
        real_access = os.access
        with mock.patch(
            "benchmarktool.runscript.check.os.access",
            side_effect=lambda path, mode: (
                False if str(path).endswith("solver-v1") and mode == os.X_OK else real_access(path, mode)
            ),
        ):
            result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("not executable", stderr)

    def test_unreadable_solver(self):
        """
        Test a solver without read permission.
        """
        real_access = os.access
        with mock.patch(
            "benchmarktool.runscript.check.os.access",
            side_effect=lambda path, mode: (
                False if str(path).endswith("solver-v1") and mode == os.R_OK else real_access(path, mode)
            ),
        ):
            result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("not readable", stderr)

    def test_path_runlim_is_checked(self):
        """
        Test that runlim referenced via PATH must be installed.
        """
        self.write("templates/run.sh", 'runlim "{solver}" {files}')
        with mock.patch("benchmarktool.runscript.check.shutil.which", return_value=None):
            result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("runlim was not found on PATH", stderr)

    def test_invalid_variable_range_reports_error(self):
        """
        Test that an invalid setting variable range is reported.
        """
        xml = self.runscript().replace(
            '<setting name="s" />',
            '<setting name="s"><variable cmd="--x" value="1,2,0"/></setting>',
        )
        self.write("runscript.xml", xml)
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("Step value cannot be zero", stderr)

    def test_setting_encoding_and_empty_project(self):
        """
        Test a missing setting encoding and a project without matching runspecs.
        """
        self.write(
            "runscript.xml",
            self.runscript(setting='tag="selected"').replace(
                '<setting name="s" tag="selected"/>',
                '<setting name="s" tag="selected"><encoding file="missing.lp"/></setting>',
            ),
        )
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("Setting 's' encoding 'missing.lp'", stderr)

        self.write(
            "runscript.xml",
            self.runscript().replace(
                '<runspec machine="m" system="solver"\n                version="v1" setting="s" benchmark="b"/>',
                '<runtag machine="m" benchmark="b" tag="unmatched"/>',
            ),
        )
        result, _, stderr = self.check()
        self.assertFalse(result)
        self.assertIn("no matching runspecs", stderr)

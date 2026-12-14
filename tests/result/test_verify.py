"""
Tests for benchmark result verification.
"""

import gzip
import shutil
import tempfile
from io import StringIO
from pathlib import Path
from unittest import TestCase, mock

from benchmarktool import entry_points
from benchmarktool.result.verify import Finding, verify_results


class TestVerifyResults(TestCase):
    """
    Test cases for benchmark result verification.
    """

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)

    def make_run(self, name="run1"):
        """
        Create a run directory with .finished marker.
        """
        run_path = self.root / name
        run_path.mkdir()
        (run_path / ".finished").touch()
        return run_path

    def test_accept_gzip(self):
        """
        Test that gzip-compressed solver output is accepted.
        """
        run_path = self.make_run()
        with gzip.open(run_path / "runsolver.solver.gz", "wt", encoding="utf-8") as solver:
            solver.write("custom output\n")
        (run_path / "runsolver.watcher").write_text("[runlim] status: ok\n", encoding="utf-8")
        (run_path / "empty.err").touch()

        report = verify_results(str(self.root))

        self.assertEqual(report.runs_checked, 1)
        self.assertEqual(report.findings, [])

    def test_missing_incomplete_timeout_memory_and_nonempty_err(self):
        """
        Test that missing, incomplete, timeout, memory, and non-empty error logs are correctly reported.
        """
        timeout_run = self.make_run()
        (timeout_run / "runsolver.solver").write_text("std::bad_alloc\n", encoding="utf-8")
        (timeout_run / "runsolver.watcher").write_text("[runlim] status: out of time\n", encoding="utf-8")
        (timeout_run / "solver.err").write_text("diagnostic\n", encoding="utf-8")

        incomplete_run = self.root / "run2"
        incomplete_run.mkdir()
        (incomplete_run / "start.sh").touch()

        report = verify_results(str(self.root))
        categories = [finding.category for finding in report.findings]

        self.assertEqual(report.runs_checked, 2)
        self.assertIn("timed out", categories)
        self.assertIn("out of memory", categories)
        self.assertIn("errors", categories)
        self.assertIn("incomplete", categories)
        self.assertEqual(categories.count("missing"), 2)
        self.assertTrue(any(finding.path.endswith("solver.err") for finding in report.findings))

    def test_empty_logs_are_incomplete(self):
        """
        Test that empty plain and compressed result files are identified.
        """
        run_path = self.make_run()
        (run_path / "runsolver.solver").touch()
        with gzip.open(run_path / "runsolver.watcher.gz", "wt", encoding="utf-8"):
            pass

        report = verify_results(str(self.root))

        self.assertEqual(
            [finding.message for finding in report.findings if finding.category == "incomplete"],
            ["result log is empty", "result log is empty"],
        )

    def test_watcher_without_final_status(self):
        """
        Test that a non-empty watcher log still needs a final runlim status.
        """
        run = self.make_run()
        (run / "runsolver.solver").write_text("solver output\n", encoding="utf-8")
        watcher = run / "runsolver.watcher"
        watcher.write_text("[runlim] time: 1\n", encoding="utf-8")

        report = verify_results(str(self.root))

        self.assertEqual(
            report.findings, [Finding("incomplete", str(watcher), "watcher log has no final runlim status", str(run))]
        )

    def test_unreadable_log(self):
        """
        Test that a decompression failure is reported against the affected log.
        """
        run = self.make_run()
        solver = run / "runsolver.solver.gz"
        solver.touch()
        with mock.patch("benchmarktool.result.verify.gzip.open", side_effect=EOFError("truncated stream")):
            report = verify_results(str(self.root))

        self.assertIn(
            Finding("errors", str(solver), "cannot read result log: truncated stream", str(run)), report.findings
        )

    def test_memout(self):
        """
        Test that a runlim out-of-memory status is correctly reported.
        """
        run_path = self.make_run()
        (run_path / "runsolver.solver").write_text("solver output\n", encoding="utf-8")
        (run_path / "runsolver.watcher").write_text("[runlim] status: out of memory\n", encoding="utf-8")

        report = verify_results(str(self.root))

        self.assertEqual([finding.category for finding in report.findings], ["out of memory"])

    def test_other_errors(self):
        """
        Test that explicit error diagnostics and unknown runlim statuses are reported.
        """
        run_path = self.make_run()
        (run_path / "runsolver.solver").write_text("*** clasp ERROR: failed\n", encoding="utf-8")
        (run_path / "runsolver.watcher").write_text("[runlim] status: terminated by signal\n", encoding="utf-8")

        report = verify_results(str(self.root))

        self.assertEqual([finding.category for finding in report.findings], ["errors", "errors"])

    def test_prepare(self):
        """
        Test that the prepare step removes only markers for runs with errors.
        """
        for name, solver, status in (
            ("solver", "fatal error", "ok"),
            ("watcher", "solver output", "runlim error"),
            ("stderr", "solver output", "ok"),
            ("timeout", "solver output", "out of time"),
            ("clean", "solver output", "ok"),
        ):
            run_path = self.make_run(name)
            (run_path / "runsolver.solver").write_text(solver, encoding="utf-8")
            (run_path / "runsolver.watcher").write_text(f"[runlim] status: {status}\n", encoding="utf-8")
        (self.root / "stderr" / "solver.err").write_text("diagnostic\n", encoding="utf-8")
        args = entry_points.get_parser().parse_args(["verify", "--prepare", str(self.root)])

        with mock.patch("sys.stdout", new=StringIO()), mock.patch("sys.stderr", new=StringIO()):
            with self.assertRaises(SystemExit) as exit_error:
                args.func(args)

        self.assertEqual(exit_error.exception.code, 1)
        self.assertEqual({marker.parent.name for marker in self.root.glob("*/.finished")}, {"timeout", "clean"})

    def test_empty_dir(self):
        """
        Test that an empty directory is reported as a scan error.
        """
        report = verify_results(str(self.root))

        self.assertEqual(report.runs_checked, 0)
        self.assertEqual(report.findings[0].category, "scan error")

    def test_missing_dir(self):
        """
        Test that a missing results folder is distinguished from an empty folder.
        """
        folder = str(self.root / "missing")
        report = verify_results(folder)

        self.assertEqual(report.runs_checked, 0)
        self.assertEqual(
            report.findings, [Finding("scan error", folder, "folder not found or is not a directory", folder)]
        )

    def test_directory_scan_error(self):
        """
        Test that a walk failure identifies the directory that could not be scanned.
        """
        folder = str(self.root / "inaccessible")
        error = PermissionError(13, "access denied", folder)

        def walk(_, onerror):
            onerror(error)
            return []

        with mock.patch("benchmarktool.result.verify.os.walk", side_effect=walk):
            report = verify_results(str(self.root))

        self.assertIn(Finding("scan error", folder, str(error), folder), report.findings)

    def test_error_file_size_unavailable(self):
        """
        Test that failure to stat an error file is reported rather than aborting the scan.
        """
        run = self.make_run()
        err_file = run / "solver.err"
        err_file.touch()
        with mock.patch("benchmarktool.result.verify.os.path.getsize", side_effect=OSError("cannot stat")):
            report = verify_results(str(self.root))

        self.assertEqual(report.runs_checked, 1)
        self.assertIn(Finding("scan error", str(err_file), "cannot stat", str(run)), report.findings)

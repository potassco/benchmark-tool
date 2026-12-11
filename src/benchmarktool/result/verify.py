"""
Verify benchmark run output files.
"""

from __future__ import annotations

import gzip
import os
import re
from dataclasses import dataclass
from typing import Iterator, TextIO

_RUN_DIRECTORY = re.compile(r"run[0-9]+$")
_RUN_INDICATORS = {
    ".finished",
    "start.sh",
    "runsolver.solver",
    "runsolver.solver.gz",
    "runsolver.watcher",
    "runsolver.watcher.gz",
}
_RUNLIM_STATUS = re.compile(r"^\s*\[runlim\]\s*status:\s*(.*?)\s*$", re.IGNORECASE)
_ERROR_LINE = re.compile(r"\b(?:error|fatal error|failed|failure)\b", re.IGNORECASE)
_OUT_OF_MEMORY = re.compile(r"out of memory|std::bad_alloc", re.IGNORECASE)


@dataclass(frozen=True)
class Finding:
    """
    A problem found while verifying a benchmark run.

    Attributes:
        category (str): The category of the finding.
        path (str): The path to the file where the problem was found.
        message (str): A description of the problem.
        run_path (str): The path to the run directory containing the file.
    """

    category: str
    path: str
    message: str
    run_path: str


@dataclass(frozen=True)
class VerificationReport:
    """
    Findings and run count from a result-folder scan.

    Attributes:
        runs_checked (int): The number of run directories checked.
        findings (list[Finding]): The list of findings encountered during verification.
    """

    runs_checked: int
    findings: list[Finding]


def _open_log(path: str) -> TextIO:
    """
    Open a plain-text or gzip-compressed log.

    Attributes:
        path (str): The path to the log file.
    """
    if path.endswith(".gz"):
        return gzip.open(path, encoding="utf-8", errors="ignore", mode="rt")
    return open(path, encoding="utf-8", errors="ignore")


def _log_path(root: str, files: set[str], name: str) -> str | None:
    """
    Return the available plain or compressed path for a log.

    Attributes:
        root (str): The root directory containing the log.
        files (set[str]): The set of file names in the root directory.
        name (str): The base name of the log file.
    """
    if name in files:
        return os.path.join(root, name)
    if f"{name}.gz" in files:
        return os.path.join(root, f"{name}.gz")
    return None


def _walk(folder: str) -> tuple[list[tuple[str, set[str]]], list[Finding]]:
    """
    Find run directories and non-empty error files under a result folder.

    Attributes:
        folder (str): The root result folder to scan.
    """
    runs: list[tuple[str, set[str]]] = []
    findings: list[Finding] = []

    def on_error(error: OSError) -> None:
        findings.append(Finding("scan error", error.filename or folder, str(error), error.filename or folder))

    for root, _, names in os.walk(folder, onerror=on_error):
        files = set(names)
        if _RUN_DIRECTORY.fullmatch(os.path.basename(root)) or files & _RUN_INDICATORS:
            runs.append((root, files))
        for name in sorted(files):
            if not name.endswith(".err"):
                continue
            path = os.path.join(root, name)
            try:
                size = os.path.getsize(path)
            except OSError as exc:
                findings.append(Finding("scan error", path, str(exc), root))
                continue
            if size:
                findings.append(Finding("errors", path, f"non-empty .err file ({size} bytes)", root))
    return runs, findings


def _read_log(path: str, run_path: str, findings: list[Finding]) -> Iterator[str]:
    """
    Read a log, reporting file-access or decompression failures.

    Attributes:
        path (str): The path to the log file.
        run_path (str): The path to the run directory containing the log.
        findings (list[Finding]): The list to append findings to.
    """
    try:
        with _open_log(path) as log:
            yield from log
    except (OSError, EOFError) as exc:
        findings.append(Finding("errors", path, f"cannot read result log: {exc}", run_path))


# pylint: disable=too-many-branches
def verify_results(folder: str) -> VerificationReport:
    """
    Verify run logs and report findings beneath a result folder.

    Each run directory is expected to contain solver and watcher logs, either
    plain or gzip-compressed, and a `.finished` marker.

    Attributes:
        folder (str): The root result folder to verify.
    """
    if not os.path.isdir(folder):
        return VerificationReport(0, [Finding("scan error", folder, "folder not found or is not a directory", folder)])

    runs, findings = _walk(folder)
    if not runs:
        findings.append(Finding("scan error", folder, "no run directories or result logs found", folder))

    for run_path, files in runs:
        solver_path = _log_path(run_path, files, "runsolver.solver")
        watcher_path = _log_path(run_path, files, "runsolver.watcher")
        log_paths = (("runsolver.solver", solver_path), ("runsolver.watcher", watcher_path))
        for name, path in log_paths:
            if path is None:
                findings.append(Finding("missing", os.path.join(run_path, name), "result log is missing", run_path))

        if ".finished" not in files:
            findings.append(
                Finding("incomplete", os.path.join(run_path, ".finished"), "run has no .finished marker", run_path)
            )

        if watcher_path is not None:
            watcher_status: str | None = None
            watcher_has_content = False
            for line in _read_log(watcher_path, run_path, findings):
                watcher_has_content = watcher_has_content or bool(line.strip())
                is_runlim_error = "runlim error" in line.casefold()
                if is_runlim_error or _ERROR_LINE.search(line):
                    findings.append(Finding("errors", watcher_path, line.strip(), run_path))
                if match := _RUNLIM_STATUS.match(line):
                    watcher_status = match.group(1).strip().casefold()
            if not watcher_has_content:
                findings.append(Finding("incomplete", watcher_path, "result log is empty", run_path))
            elif watcher_status is None:
                findings.append(Finding("incomplete", watcher_path, "watcher log has no final runlim status", run_path))
            elif watcher_status == "out of time":
                findings.append(Finding("timed out", watcher_path, "runlim status: out of time", run_path))
            elif watcher_status == "out of memory":
                findings.append(Finding("out of memory", watcher_path, "runlim status: out of memory", run_path))
            elif watcher_status != "ok":
                findings.append(
                    Finding("errors", watcher_path, f"unrecognized runlim status: {watcher_status}", run_path)
                )

        if solver_path is not None:
            solver_has_content = False
            for line in _read_log(solver_path, run_path, findings):
                solver_has_content = solver_has_content or bool(line.strip())
                if _OUT_OF_MEMORY.search(line):
                    findings.append(Finding("out of memory", solver_path, line.strip(), run_path))
                elif _ERROR_LINE.search(line):
                    findings.append(Finding("errors", solver_path, line.strip(), run_path))
            if not solver_has_content:
                findings.append(Finding("incomplete", solver_path, "result log is empty", run_path))

    return VerificationReport(
        len(runs),
        sorted(findings, key=lambda finding: (finding.path, finding.category, finding.message)),
    )

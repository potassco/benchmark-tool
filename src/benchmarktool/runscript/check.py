"""
Runscript validation.
"""

import importlib.util
import os
import re
import shutil
import sys
import tokenize
from contextlib import redirect_stderr
from io import StringIO
from typing import Optional

from benchmarktool.runscript.parser import Parser
from benchmarktool.runscript.runscript import Benchmark, DistJob, Runscript, System

# dummy values used to validate template placeholders
_RUN_FIELDS: dict[str, object] = {
    **dict.fromkeys(
        (
            "root",
            "options",
            "solver",
            "sys_cmd",
            "sys_cmd_post",
            "setting_cmd",
            "setting_cmd_post",
            "inst_cmd",
            "inst_cmd_post",
            "files",
            "encodings",
        ),
        "",
    ),
    "memout": 1,
    "timeout": 1,
}
_DIST_FIELDS: dict[str, object] = {
    **dict.fromkeys(("walltime", "jobs", "partition", "dist_options"), ""),
    "cpt": 1,
    "mem": 1,
}


class Checker:
    """
    Collect diagnostics for the resources used by a runscript.
    """

    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self._seen: set[tuple[str, str]] = set()
        self._templates: dict[tuple[str, str], Optional[str]] = {}

    def _once(self, kind: str, key: str) -> bool:
        """
        Return whether the given resource is checked for the first time.
        """
        if (kind, key) in self._seen:
            return False
        self._seen.add((kind, key))
        return True

    def _file(self, path: str, description: str, executable: bool = False) -> None:
        """
        Check that a file exists and is readable (and executable if required).
        """
        if not self._once("file", path):
            return
        if not os.path.isfile(path):
            self.errors.append(f"{description} '{path}' is not a file; create it or correct the path.")
        elif not os.access(path, os.R_OK):
            self.errors.append(f"{description} '{path}' is not readable; check its permissions.")
        elif executable and not os.access(path, os.X_OK):
            self.errors.append(f"{description} '{path}' is not executable; adjust its permissions.")

    def _template(self, path: str, kind: str) -> Optional[str]:
        """
        Read a template and validate its placeholders.
        Returns the template content, or None if it cannot be read.
        """
        key = (path, kind)
        if key in self._templates:
            return self._templates[key]
        self._templates[key] = None
        try:
            with open(path, encoding="utf-8") as file:
                template = file.read()
        except (OSError, UnicodeError) as exc:
            self.errors.append(f"Cannot read {kind} template '{path}': {exc}; check the path and permissions.")
            return None
        try:
            template.format(**(_RUN_FIELDS if kind == "run" else _DIST_FIELDS))
        except (KeyError, IndexError, ValueError, AttributeError, TypeError) as exc:
            self.errors.append(f"Invalid {kind} template '{path}': {exc}; check placeholders and escaped braces.")
        self._templates[key] = template
        return template

    def _parser(self, name: str) -> None:
        """
        Check that a result parser exists; custom parsers are compiled but not imported.
        """
        if not self._once("parser", name):
            return
        path = os.path.join("resultparsers", f"{name}.py")
        if not name:
            self.errors.append("Result parser name is empty; specify a parser in the system's measures attribute.")
        elif os.path.isfile(path):
            try:
                with tokenize.open(path) as source:
                    compile(source.read(), path, "exec")
                self.warnings.append(
                    f"Custom result parser '{path}' was not imported; "
                    "its dependencies and parse function are unverified."
                )
            except (OSError, SyntaxError, UnicodeError) as exc:
                self.errors.append(f"Cannot compile result parser '{path}': {exc}")
        elif importlib.util.find_spec(f"benchmarktool.resultparser.{name}") is None:
            self.errors.append(f"Result parser '{name}' not found; add '{path}' or use an included parser.")

    def _system(self, system: System) -> None:
        """
        Check the run template of a system, the programs it references, and its result parser.
        """
        template = self._template(system.config.template, "run")
        if template is not None:
            active = "\n".join(line for line in template.splitlines() if not line.lstrip().startswith("#"))
            if "{solver}" in active:
                solver = f"{system.name}-{system.version}"
                self._file(os.path.join("programs", solver), f"System '{solver}' executable", executable=True)
            if "{root}/programs/runlim" in active:
                self._file(os.path.join("programs", "runlim"), "runlim executable", executable=True)
            elif re.search(r"(?:^|[\s;&|])runlim(?:\s|$)", active) and not shutil.which("runlim"):
                self.errors.append("runlim was not found on PATH; install it on the execution host.")
            if "{root}/programs/gcat.sh" in active:
                self._file(os.path.join("programs", "gcat.sh"), "Input helper", executable=True)
        self._parser(system.measures)

    def _benchmark(self, benchmark: Benchmark) -> None:
        """
        Check benchmark paths, encodings, and instances.
        """
        name = benchmark.name
        if not self._once("benchmark", name):
            return
        for element in benchmark.elements:
            if not os.path.isdir(element.path):
                self.errors.append(f"Benchmark '{name}' directory '{element.path}' not found; correct the path.")
            for encoding in sorted(element.encodings):
                self._file(encoding, f"Benchmark '{name}' encoding")
            if isinstance(element, Benchmark.Files):
                for group, files in element.files.items():
                    for file in sorted(files):
                        self._file(os.path.join(element.path, file), f"Benchmark '{name}' instance '{group}'")
        warnings = StringIO()
        with redirect_stderr(warnings):
            benchmark.init()
        self.errors.extend(f"Benchmark '{name}': {warning}" for warning in warnings.getvalue().splitlines())
        if not any(benchmark.instances.values()):
            self.errors.append(f"Benchmark '{name}' has no usable instances; check paths and filters.")

    def spec(self, path: str) -> None:
        """
        Check that a benchmark spec directory contains a spec.xml file.
        """
        if not os.path.isdir(path):
            self.errors.append(f"Benchmark spec directory '{path}' not found; correct the spec path.")
            return
        walk = os.walk(
            path, onerror=lambda exc: self.errors.append(f"Cannot scan benchmark spec directory '{path}': {exc}")
        )
        if not any("spec.xml" in files for _, _, files in walk):
            self.errors.append(f"No spec.xml found under '{path}'; check the benchmark spec path.")

    def check(self, run: Runscript) -> None:
        """
        Check all resources used by the projects of a runscript.
        """
        if not run.projects:
            self.errors.append("Runscript has no projects; add a project with at least one runspec.")
        for project in run.projects.values():
            runspecs = [runspec for group in project.runspecs.values() for runspec in group]
            if not runspecs:
                self.errors.append(f"Project '{project.name}' has no matching runspecs; check its references and tags.")
            for runspec in runspecs:
                self._system(runspec.system)
                if isinstance(project.job, DistJob):
                    self._template(runspec.setting.dist_template, "distributed")
                for paths in runspec.setting.encodings.values():
                    for path in sorted(paths):
                        self._file(path, f"Setting '{runspec.setting.name}' encoding")
                self._benchmark(runspec.benchmark)


def check_runscript(path: str) -> bool:
    """
    Validate a runscript and report diagnostics. Returns whether the check passed.

    Attributes:
        path (str): Path to the runscript file.
    """
    parser = Parser()
    doc = parser.parse_file(path, os.path.join(os.path.dirname(__file__), "schemas"), "runscript.xsd")
    checker = Checker()
    # spec directories are checked up front, since parsing silently ignores missing ones
    for spec in doc.xpath("./benchmark/spec"):
        checker.spec(spec.get("path"))
    parse_warnings = StringIO()
    try:
        with redirect_stderr(parse_warnings):
            run = parser.parse(path)
    except (KeyError, ValueError) as exc:
        checker.errors.append(f"Cannot resolve runscript '{path}': {exc}; check names, references, and values.")
    else:
        checker.check(run)
    for warning in parse_warnings.getvalue().splitlines():
        if "*** WARNING: skipping" in warning:
            checker.errors.append(warning)
        else:
            sys.stderr.write(f"{warning}\n")
    sys.stderr.writelines(f"*** WARNING: {message}\n" for message in checker.warnings)
    sys.stderr.writelines(f"*** ERROR: {message}\n" for message in checker.errors)
    if checker.errors:
        return False
    print("Preflight check passed. Runtime environment and custom template dependencies are not fully verified.")
    return True

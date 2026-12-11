---
title: "Checking a runscript"
icon: "material/play-outline"
---

Run `btool check` from your benchmark directory before generating jobs:

```bash
btool check ./runscripts/runscript-example.xml
```

The command validates the runscript XML and checks the resources its projects
use, including benchmark instances, encodings, template placeholders, solver
executables, and result parsers. Errors cause a nonzero exit; warnings alone do not.

A successful check does not guarantee that jobs will run. The `check` command
does not generate or run jobs. For custom result parsers, it checks only that
the file exists and has valid Python syntax. It does not verify that the parser
is implemented correctly.

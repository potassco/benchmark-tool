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

A passing check does not guarantee that jobs will run: `check` neither generates
nor runs jobs, and it checks custom result parsers for syntax without importing them.

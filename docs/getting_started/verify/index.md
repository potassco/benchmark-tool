---
title: "Result verifier"
icon: "material/play-outline"
---

The `verify` subcommand checks runs inside a result folder for missing or
incomplete solver/watcher logs, runlim timeouts and out-of-memory results,
explicit solver/runlim errors, and non-empty `.err` files. It accepts plain or
gzip-compressed runsolver logs. Solver output formats are not validated.

```bash
btool verify [--prepare] <folder>
```

By default, `verify` only reports findings. With `--prepare`, it also removes
the `.finished` marker from each run with a finding in the `errors` category,
so those runs can be rerun using the `-e` option of the `gen`subcommand.

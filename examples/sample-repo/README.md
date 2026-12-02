# Sample repo

A tiny repo used by the code-navigation eval in the `local-gpu` and `full`
profiles. It is intentionally small: the point is the citation, not the code.

```
src/config.py   load_config()
src/cli.py      calls load_config()
tests/test_config.py
```

Expected answers:

- `Where is load_config defined?` → `src/config.py:1`
- `Who calls load_config?` → `src/cli.py:4`, `tests/test_config.py:3`
- `What breaks if I rename load_config?` → both call sites.

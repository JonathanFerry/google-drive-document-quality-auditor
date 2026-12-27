# Contributing

```bash
pip install -e '.[dev]' -c constraints.txt
pytest                                       # no account or network needed
ruff check . && ruff format --check . && mypy
python -m benchmark.run --check
python scripts/leak_guard.py
```

- Fix a bug by first adding a test that fails because of it.
- Before a push, run `python scripts/leak_guard.py --words-from-scan` and `python scripts/leak_guard.py --history` if you use the tool on a Drive of your own. A new kind of file has to be added to `BELONGS` in that script and to `.gitignore`.
- Publish with `python scripts/release.py COMMIT --publish`, and in no other way. It asks GitHub whether every job of CI passed on exactly that commit on `main`, and stops at anything else. If you add a job or a platform to CI, add it to `REQUIRED` there: a test compares the two.
- Never add a real document, scan, report, sign-in or name, not even in an issue. `tests/support.py` has a made-up Google Drive, and `tests/data/make.py` makes the Office files.
- Existing files in a Drive are never changed. Only `drivenorm/publish.py` may write to Google, and only to a report it made. A test enforces the first part, and the permissions do the rest.
- When a reader starts to collect something else, raise `FACTS_VERSION` in `drivenorm/store.py`, so that old scans are not mixed with new ones.
- If a change moves the benchmark, save the new development results in the same commit and say why in the changelog. Don't tune anything on the held-out set ([validation](docs/validation.md)).

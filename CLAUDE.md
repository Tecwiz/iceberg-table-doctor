# Working rules for AI assistants in this repository

This project was built with agentic AI tools working under these rules.

## Never

- Write to a table or its storage. The doctor reads metadata and lists files, nothing else (ADR 0001).
- Let a language model decide a verdict. Each check is a plain rule with a threshold (ADR 0002).
- Loosen a threshold or a test to make a table pass.
- Put credentials, real company table names or real data in any file. Catalog secrets come from `${ENV}` in the config.
- Commit or push without being asked.

## Always

- Add a rule test (hand-built table state) and, where it can be reproduced, a real-table test for every new check or change.
- Check Iceberg facts (property names, defaults, procedure syntax) against the Apache Iceberg docs and record the page in the ADR.
- Run `ruff check .`, `ruff format --check .` and `pytest` after changes and report the results.
- Mark anything not tested against a real system as untested in the README.

## Style

Plain British English, short sentences, no marketing language.

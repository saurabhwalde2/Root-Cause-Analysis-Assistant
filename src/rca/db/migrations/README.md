# Schema migrations

`db/init/02_schema.sql` is schema version 1. It runs only when the database volume is empty.
Any change to an existing database goes here as a new file, applied with `rca-migrate`.

- Name: `NNNN_short_name.sql`, four digits, starting at `0002`, one number per file.
- Each file runs once, in its own transaction, as `rca_owner`. Keep it to DDL and the grants
  the change needs, and make it safe on a database that already holds data.
- Never edit a file that has been applied anywhere. Fix it with a new file.
- When a file adds or changes a table, update `db/init/02_schema.sql` (or `03_grants.sql`) to
  match. A fresh database then starts complete, and `rca-migrate` only records the version.
  Write such a file with `IF NOT EXISTS` / `IF EXISTS` so it is a no-op there.
- Update `DATA_DICTIONARY.md` in the same change.
- Apply it before starting the new code: the API refuses to start while a file here is missing
  from the database. A database ahead of the code is accepted, so the code can be rolled back.

`app.schema_version` lists what has been applied:

```powershell
uv run rca-migrate
docker compose --profile seed run --rm seed rca-migrate
```

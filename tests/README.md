# Tests

Run with pytest and `pytest-homeassistant-custom-component` (`requirements_test.txt`).
CI runs them on Linux (`.github/workflows/tests.yml`).

Home Assistant can't run on Windows (no `fcntl`), so locally use WSL:

```powershell
wsl -d Ubuntu -- bash /mnt/c/<path to repo>/scripts/test.sh
```

`scripts/test.sh` uses the venv at `$HATEST_ENV` (default `/root/hatest/env`). Pass pytest
arguments straight through, e.g. `-k backfill`.

Tests never touch the network: `FakeKraken` in `test_energy.py` answers the GraphQL
queries from canned data. Tests that freeze time must patch `energy.asyncio.sleep`
(see `_no_sleep`), otherwise the pause between pages never elapses and the test hangs.

## Mutation testing

Line coverage says code ran, not that a test would notice if it were wrong. mutmut
changes the code one small way at a time (`>` to `>=`, `+` to `-`, a guard removed) and
reruns the tests. A **surviving** mutant is a change no test caught.

```powershell
wsl -d Ubuntu -- bash /mnt/c/<path to repo>/scripts/mutate.sh run      # ~10 minutes
wsl -d Ubuntu -- bash /mnt/c/<path to repo>/scripts/mutate.sh results  # list survivors
wsl -d Ubuntu -- bash /mnt/c/<path to repo>/scripts/mutate.sh show <mutant name>
```

Last full run (`__init__.py`, `auth.py`, `coordinator.py`, `energy.py`): no survivors. Mutants
that cannot change behaviour (header lookups are case-insensitive, `parse_datetime("XXXX")` is
`None` like `""`, `int(x / 60)` equals `int(x // 60)` for positive numbers, and similar) are
skipped with a `# pragma: no mutate: <reason>` comment on their line, so any survivor is a real gap.

Tests that fake an API call in a loop use `_guard` so a mutant that makes the loop infinite
fails fast. Without it the test fake piles up memory until the machine runs out.

WSL shuts down when no `wsl` session is attached, which kills a detached run: keep the `wsl`
command open. If a run is cut short, `mutmut run` resumes where it stopped.

A weekly GitHub Actions job (`.github/workflows/mutation.yml`, Mondays 03:00 UTC, or run it by hand
from the Actions tab) does the same run on Linux and fails if any mutant survives
(`MAX_SURVIVORS: 0`). The full list is attached to the run as the `mutmut-results` artifact. If it
fails, add a test for the gap. For a mutant that cannot change behaviour, add
`# pragma: no mutate: <reason>` to its line (it skips every mutation on that line).

Line coverage (`pytest --cov=custom_components.eon_next_home`): 87% overall. The four mutated modules,
`const.py` and `energy_entity.py` are at 100%. Weakest: `switch.py` 65%,
`time.py` 69%, `number.py` 77%, `binary_sensor.py` 85%, `sensor.py` 92%.

Config is in `pyproject.toml`. The platform files (`sensor.py` and similar) are not mutated. Log
wording and sleep lengths are mostly pinned too, but don't write brittle tests for a new
equivalent mutant: mark it with the pragma.

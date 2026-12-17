# Tests

End-to-end tests for Tuber Eats. They start the app locally with their own config, a scratch SQLite database
and a fake Reggie (`helpers/fake_reggie.py`), then go through the pages as different users. Slack, SMS and
email are stubbed.

## Running

    pip install pytest
    python -m pytest

Run from the repo root. To run one file, or only the tests matching a name:

    python -m pytest tests/test_meal_lifecycle.py
    python -m pytest -k locking

One test is skipped unless you pass `--live` (below).

## What's covered

The tests log in as a volunteer, a department head, a food manager, Staff Suite staff and an admin. Between
them they follow a meal from creation through ordering, DH approval, locking and completing a department's
bundle, and dine-in check-in. They also check carryout and dine-in eligibility, which pages each role can
open, and what the app does when Reggie's responses change. A test fails if a page leaves its database
session open or if anything tries to reach a real outside service.

Label PDFs, the exports and meal import, and the Slack events endpoint aren't covered.

## When Reggie changes

`helpers/reggie_contract.py` lists the Reggie fields the app relies on. To compare that list with what Reggie
returns now:

    python -m pytest --live

This only reads from Reggie, using the URL and key in `devconfig.json`.

    --live-config testingserver.json     use another config file
    --live-badge 25 --live-badge 3500    check these badges instead of scanning 1-60

At least one of the badges has to have a shift. If it reports a difference, update `reggie_contract.py` and
`fake_reggie.py` to match, then run the normal tests to see what breaks in the app.

## Adding tests

Copy the closest existing test. The shared fixtures (`app`, `reggie`, `outbox`, `lunch`, `sam`, `dana`, `amy`)
are in `conftest.py`, and new eligibility cases go in the `RULES` table in `test_eligibility_rules.py`. Tests
use the running app through the `app` fixture and shouldn't import app modules.

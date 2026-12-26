"""
How the app copes with changes to Reggie's API:

  - the fake Reggie used by the tests matches helpers/reggie_contract.py
  - layouts Reggie has used before (or could switch to) give the same eligibility results
  - a required field going missing is an error, not a silent "not eligible"
  - with --live, the real Reggie matches the contract
"""
import copy
import json
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import pytz
import requests

from helpers.fake_reggie import Person, Shift, without
from helpers.harness import GUARD, REPO
from helpers.reggie_contract import ATTENDEE_FULL, CONTRACT, problems
from helpers.steps import BROKEN, NO, YES, carryout_verdict, dinein_verdict


def test_fake_reggie_matches_contract(reggie, lunch):
    people = [reggie.add(person) for person in (
        Person('Avery Attendee'),
        Person('Valerie Volunteer', shifts=[Shift.during(lunch)], allergies=['Vegan'], allergy_notes='and no peanuts'),
        Person('Dana Depthead', badge_type='Staff', dept_head=True),
        Person('Patrick Prereg', badge_num=None),
    )]

    def result(method, *params):
        return reggie.answer(method, list(params))[1]['result']

    found = problems(CONTRACT['config.info'], result('config.info'))
    found += problems(CONTRACT['dept.list'], result('dept.list'))
    for person in people:
        found += problems(CONTRACT['attendee.login'],
                          result('attendee.login', person.first_name, person.last_name, person.email, person.zip_code))
        found += problems(CONTRACT['attendee.search'], result('attendee.search', person.public_id))
        found += problems(CONTRACT['attendee.search (full)'], result('attendee.search', person.public_id, True))
        if person.badge_num:
            found += problems(CONTRACT['attendee.lookup'], result('attendee.lookup', person.badge_num))
            found += problems(CONTRACT['attendee.lookup (full)'], result('attendee.lookup', person.badge_num, True))
    found += problems(CONTRACT['error'], reggie.answer('attendee.lookup', [99999999])[1]['error'])

    assert found == []


def test_contract_check_catches_changes(reggie, lunch):
    valerie = Person('Valerie Volunteer', shifts=[Shift.during(lunch)]).to_reggie(full=True)
    assert problems(ATTENDEE_FULL, valerie) == []

    # Reggie sent duration instead of end_time for a while in late 2026
    changed = copy.deepcopy(valerie)
    del changed['shifts'][0]['job']['end_time']
    changed['shifts'][0]['job']['duration'] = 120
    assert problems(ATTENDEE_FULL, changed) == ['shifts[0].job.end_time is missing']

    # wrong types
    changed = dict(valerie, weighted_hours='12.0', is_dept_head='false')
    assert problems(ATTENDEE_FULL, changed) == ['is_dept_head should be bool, got str',
                                                'weighted_hours should be int or float, got str']

    # optional fields missing
    changed = {field: value for field, value in valerie.items() if field not in ('is_dept_head', 'shifts')}
    assert problems(ATTENDEE_FULL, changed) == []


def test_contract_accepts_us_eastern(monkeypatch):
    # newer Ubuntu doesn't have the US/ names
    def not_found(name):
        raise pytz.UnknownTimeZoneError(name)

    monkeypatch.setattr(pytz, 'timezone', not_found)
    assert problems(CONTRACT['config.info']['EVENT_TIMEZONE'], 'US/Eastern') == []


# Each of these edits an attendee record into a layout Reggie has used before, or could switch to.

def unchanged(attendee):
    pass


def is_dept_head_only_sent_when_true(attendee):
    # how it was before 2027
    if not attendee.get('is_dept_head'):
        attendee.pop('is_dept_head', None)


def empty_shifts_list(attendee):
    if 'weighted_hours' in attendee:  # only full lookups have shifts
        attendee.setdefault('shifts', [])


def naive_shift_times(attendee):
    # '2027-01-07 13:00:00', how times were sent before 2027
    for shift in attendee.get('shifts', []):
        for field in ('start_time', 'end_time'):
            shift['job'][field] = shift['job'][field][:19].replace('T', ' ')


def shift_times_with_eastern_offset(attendee):
    eastern = timezone(timedelta(hours=-5))
    for shift in attendee.get('shifts', []):
        for field in ('start_time', 'end_time'):
            time = datetime.fromisoformat(shift['job'][field])
            shift['job'][field] = time.astimezone(eastern).isoformat()


def food_restrictions_omitted(attendee):
    if attendee.get('food_restrictions') is None:
        attendee.pop('food_restrictions', None)


def extra_fields(attendee):
    attendee['pronouns'] = 'they/them'
    for shift in attendee.get('shifts', []):
        shift['job']['location'] = 'Expo Hall A'


VARIATIONS = [unchanged, is_dept_head_only_sent_when_true, empty_shifts_list, naive_shift_times,
              shift_times_with_eastern_offset, food_restrictions_omitted, extra_fields]


@pytest.mark.parametrize('variation', VARIATIONS, ids=[v.__name__ for v in VARIATIONS])
def test_eligibility_same_for_each_variation(app, reggie, lunch, sam, variation):
    people = [
        # (person, dine-in, carryout, sees DH pages)
        (Person('Avery Attendee'), NO, NO, False),
        (Person('Valerie Volunteer', shifts=[Shift.during(lunch)], weighted_hours=12), YES, YES, False),
        (Person('Lisa Latershift', shifts=[Shift.after(lunch)], weighted_hours=12), YES, NO, False),
        (Person('Dana Depthead', dept_head=True), YES, YES, True),
    ]
    reggie.change_attendees(variation)
    sam_browser = app.login(sam)

    for person, dine_in, carryout, dept_head in people:
        reggie.add(person)
        answers = dict(who=person.full_name,
                       carryout=carryout_verdict(app, person, lunch),
                       dine_in=dinein_verdict(sam_browser, person),
                       dept_head='Dept Orders' in app.login(person).page)
        assert answers == dict(who=person.full_name, carryout=carryout, dine_in=dine_in, dept_head=dept_head)


# the fields in reggie_contract.py that are not Optional
REQUIRED_FIELDS = ['public_id', 'id', 'badge_num', 'full_name', 'badge_type_label', 'worked_hours',
                   'weighted_hours', 'shifts.job.start_time', 'shifts.job.end_time', 'shifts.job.extra15']


@pytest.mark.parametrize('field', REQUIRED_FIELDS)
def test_missing_field_is_not_a_silent_no(app, reggie, lunch, sam, field):
    """
    If Reggie drops a field we need, an error page is fine. Telling an eligible person "not eligible" is not,
    so this fails if a .get(field, default) hides the missing field and flips the result.
    """
    # the shift runs into lunch, so both its start_time and end_time matter
    valerie = reggie.add(Person('Valerie Volunteer', shifts=[Shift.into(lunch)], weighted_hours=12))
    sam_browser = app.login(sam)  # logged in before the change

    reggie.change_attendees(without(field))

    assert carryout_verdict(app, valerie, lunch) in (YES, BROKEN), f'carryout refused without {field!r}'
    assert dinein_verdict(sam_browser, valerie) in (YES, BROKEN), f'check-in refused without {field!r}'


@pytest.mark.live
def test_real_reggie_matches_contract(request, capsys):
    """Read-only. Uses the URL and key from --live-config, and checks the --live-badge badges or scans 1-60."""
    config_file = Path(request.config.getoption('--live-config'))
    if not config_file.is_absolute():
        config_file = REPO / config_file
    if not config_file.exists():
        pytest.fail(f'{config_file} not found, pass --live-config', pytrace=False)
    settings = json.loads(config_file.read_text())
    endpoint = settings['api_endpoint']
    key = (REPO / settings['uber_key_location']).read_text().strip()

    def ask(method, *params):
        request_body = {'method': method, 'params': list(params)} if params else {'method': method}
        return requests.post(endpoint, json=request_body, headers={'X-Auth-Token': key}, timeout=60).json()

    found = []
    seen = dict(people=0, with_shifts=0, without_shifts=0, with_food_restrictions=0)

    def check(what, expected, answer):
        found.extend(f'{what}: {problem}' for problem in problems(expected, answer))

    with GUARD.allowing(urlsplit(endpoint).hostname):
        check('config.info', CONTRACT['config.info'], ask('config.info').get('result'))
        check('dept.list', CONTRACT['dept.list'], ask('dept.list').get('result'))
        check('attendee.lookup for an unused badge', {'error': CONTRACT['error']},
              ask('attendee.lookup', 99999999, True))

        chosen = request.config.getoption('--live-badge')
        for badge in chosen or range(1, 61):
            answer = ask('attendee.lookup', badge, True)
            if 'result' not in answer:
                if chosen:
                    found.append(f'badge {badge}: not found')
                continue
            person = answer['result']
            seen['people'] += 1
            seen['with_shifts' if person.get('shifts') else 'without_shifts'] += 1
            seen['with_food_restrictions'] += bool(person.get('food_restrictions'))
            check(f'attendee.lookup (full) for badge {badge}', CONTRACT['attendee.lookup (full)'], person)
            if chosen or seen['people'] <= 3 or person.get('shifts'):
                check(f'attendee.lookup for badge {badge}', CONTRACT['attendee.lookup'],
                      ask('attendee.lookup', badge).get('result'))
                # login searches by public_id to find out if they are a department head
                # full search is for the shifts of people with no badge number yet
                for method, full in (('attendee.search', []), ('attendee.search (full)', [True])):
                    matches = ask('attendee.search', person.get('public_id'), *full).get('result')
                    check(f'{method} for badge {badge}', CONTRACT[method], matches)
                    if not (isinstance(matches, list) and matches and isinstance(matches[0], dict)
                            and matches[0].get('public_id') == person.get('public_id')):
                        found.append(f'{method} for badge {badge}: no match on their public_id')
                    elif full and len(matches[0].get('shifts') or []) != len(person.get('shifts') or []):
                        found.append(f'{method} for badge {badge}: not the same shifts as attendee.lookup')
            if not chosen and seen['people'] >= 3 and seen['with_shifts'] and seen['without_shifts']:
                break

    with capsys.disabled():
        print(f'\nChecked {endpoint}: {seen["people"]} people, {seen["with_shifts"]} with shifts, '
              f'{seen["with_food_restrictions"]} with food restrictions.')
    if found:
        pytest.fail('Reggie does not match reggie_contract.py:\n  ' + '\n  '.join(found) +
                    '\nSee "When Reggie changes" in tests/README.md.', pytrace=False)
    if not seen['people']:
        pytest.fail('No attendees found. Pass some badge numbers with --live-badge.', pytrace=False)
    if not seen['with_shifts']:
        pytest.fail('None of the badges checked has a shift, so the shift fields were not checked. '
                    'Pass --live-badge for someone who has one.', pytrace=False)
    if not seen['with_food_restrictions']:
        warnings.warn('food_restrictions was not checked, none of the badges checked has any. '
                      'Pass --live-badge for someone who does.')

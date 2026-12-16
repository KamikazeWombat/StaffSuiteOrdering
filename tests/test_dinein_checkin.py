"""Dine-in check-in (badge scans). Who is eligible is covered in test_eligibility_rules.py."""
import pytest

from helpers.fake_reggie import Person, Shift
from helpers.steps import open_dept_bundle, order_meal, scan_badge


def test_checkin_page_during_meal(app, lunch, sam):
    assert 'Check in diners for Lunch' in app.login(sam).click('Dine-In Check-In')


def test_checkin_page_between_meals(app, sam):
    assert 'Check in diners for non-mealtime period' in app.login(sam).click('Dine-In Check-In')


def test_ineligible_scan_is_refused(app, reggie, lunch, sam):
    avery = reggie.add(Person('Avery Attendee'))

    result = scan_badge(app.login(sam), avery.badge_num)

    assert result['success'] is False
    assert result['reason'].startswith('Attendee is not eligible for Staff Suite by normal rules.')
    assert app.checkins() == []


def test_repeat_scan_during_meal(app, reggie, lunch, sam):
    valerie = reggie.add(Person('Valerie Volunteer', weighted_hours=12))
    sam_browser = app.login(sam)

    first, second = scan_badge(sam_browser, valerie.badge_num), scan_badge(sam_browser, valerie.badge_num)

    assert first['success'] and second['success']
    assert app.checkins() == [dict(who='Valerie Volunteer', meal='Lunch', repeat=False),
                              dict(who='Valerie Volunteer', meal='Lunch', repeat=True)]


def test_repeat_scan_between_meals(app, reggie, sam):
    valerie = reggie.add(Person('Valerie Volunteer', weighted_hours=12))
    sam_browser = app.login(sam)

    first, second = scan_badge(sam_browser, valerie.badge_num), scan_badge(sam_browser, valerie.badge_num)

    assert first['success'] and second['success']
    assert app.checkins() == [dict(who='Valerie Volunteer', meal=None, repeat=False),
                              dict(who='Valerie Volunteer', meal=None, repeat=True)]


@pytest.mark.parametrize('order_is', ['eligible', 'approved by a DH'])
def test_scan_refused_when_carryout_order_is_being_made(app, reggie, lunch, sam, dana, order_is):
    if order_is == 'eligible':
        diner = reggie.add(Person('Valerie Volunteer', shifts=[Shift.during(lunch)], weighted_hours=12))
        order_meal(app.login(diner), lunch, pickup_at='TechOps', entree='Tofu')
    else:
        diner = reggie.add(Person('Steven Staffbadge', badge_type='Staff'))
        order_meal(app.login(diner), lunch, pickup_at='TechOps', entree='Tofu')
        open_dept_bundle(app.login(dana), lunch, 'TechOps').row('Steven Staffbadge').click('Approve')

    result = scan_badge(app.login(sam), diner.badge_num)

    assert result['success'] is False
    assert result['reason'] == 'Attendee has placed a delivery order for this meal.  Do they need to pick it up?'
    assert app.checkins() == []


def test_scan_allowed_when_carryout_order_is_not_eligible(app, reggie, lunch, sam):
    steven = reggie.add(Person('Steven Staffbadge', badge_type='Staff'))  # no shift during lunch
    order_meal(app.login(steven), lunch, pickup_at='Marketplace', entree='Tofu')

    result = scan_badge(app.login(sam), steven.badge_num)

    assert result['success'] is True
    assert app.checkins() == [dict(who='Steven Staffbadge', meal='Lunch', repeat=False)]


def test_scan_flags_allergies(app, reggie, sam):
    listed = reggie.add(Person('Alice Allergy', badge_type='Staff', allergies=['Peanut']))
    written = reggie.add(Person('Wendy Writtennote', badge_type='Staff', allergy_notes='Shellfish makes me very ill'))
    neither = reggie.add(Person('Nathan Noallergies', badge_type='Staff'))
    sam_browser = app.login(sam)

    flagged = {person.first_name: scan_badge(sam_browser, person.badge_num)['has_allergy']
               for person in (listed, written, neither)}

    assert flagged == {'Alice': True, 'Wendy': True, 'Nathan': False}


@pytest.mark.parametrize('typed, reason', [
    ('', 'Scan field blank?'),
    ('abc', 'Not a number?'),
    ('424242', 'Badge # 424242 is not found in Reggie'),
    ('~not-a-real-barcode', 'Could not locate badge.'),
])
def test_bad_scan_reasons(app, sam, typed, reason):
    result = scan_badge(app.login(sam), typed)

    assert (result['success'], result['reason']) == (False, reason)
    assert app.checkins() == []


def test_barcode_scan_is_looked_up_in_reggie(app, reggie, sam):
    valerie = reggie.add(Person('Valerie Volunteer', weighted_hours=12))
    reggie.barcodes['~Xy+7/Zq'] = valerie.badge_num  # scanned barcodes start with ~ and can contain a +

    result = scan_badge(app.login(sam), '~Xy+7/Zq')

    assert (result['success'], result['badge']) == (True, valerie.badge_num)
    assert reggie.calls_to('barcode.lookup_badge_number_from_barcode') == [['~Xy+7/Zq']]


def test_checkin_when_badge_was_assigned_after_first_login(app, reggie, sam):
    """The attendee row was created without a badge number. This used to crash check-in."""
    patrick = reggie.add(Person('Patrick Prereg', badge_num=None, weighted_hours=12))
    app.login(patrick)
    patrick.badge_num = 2468

    result = scan_badge(app.login(sam), 2468)

    assert result['success'] is True
    assert app.attendees()['Patrick Prereg'] == 2468
    assert app.checkins() == [dict(who='Patrick Prereg', meal=None, repeat=False)]

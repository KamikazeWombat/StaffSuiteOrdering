"""
Eligibility rules, as given by the Staff Suite devs.

Carryout: a shift that overlaps the meal.
Dine-in:  at least ss_hours (12) weighted hours, or a Staff badge.
Both:     Guest and Contractor badges, department heads, food managers, VIPs.
"""
import pytest

from helpers.fake_reggie import Person, Shift
from helpers.steps import NO, YES, carryout_verdict, dinein_verdict

RULES = [
    # (case, Person kwargs, dine-in, carryout)
    ('attendee, not volunteering', dict(), NO, NO),
    ('12h, shift during lunch', dict(weighted_hours=12, shift='during lunch'), YES, YES),
    ('12h, shift runs into lunch', dict(weighted_hours=12, shift='into lunch'), YES, YES),
    ('12h, shift spans lunch', dict(weighted_hours=12, shift='around lunch'), YES, YES),
    ('12h, shift at another time', dict(weighted_hours=12, shift='another time'), YES, NO),
    ('4h, shift during lunch', dict(weighted_hours=4, shift='during lunch'), NO, YES),
    ('12h already worked', dict(weighted_hours=6, worked_hours=12), YES, NO),
    ('Staff badge, no shifts', dict(badge_type='Staff'), YES, NO),
    ('Contractor badge, no shifts', dict(badge_type='Contractor'), YES, YES),
    ('Guest badge, no shifts', dict(badge_type='Guest'), YES, YES),
    ('department head, no shifts', dict(dept_head=True), YES, YES),
]


def someone(lunch, shift=None, **kwargs):
    shifts = {None: [], 'during lunch': [Shift.during(lunch)], 'into lunch': [Shift.into(lunch)],
              'around lunch': [Shift.around(lunch)], 'another time': [Shift.after(lunch)]}[shift]
    return Person('Jordan Person', shifts=shifts, **kwargs)


@pytest.mark.parametrize('case, kwargs, dine_in, carryout', RULES, ids=[rule[0] for rule in RULES])
def test_eligibility(app, reggie, lunch, sam, case, kwargs, dine_in, carryout):
    person = reggie.add(someone(lunch, **kwargs))

    assert carryout_verdict(app, person, lunch) == carryout
    # the warning on the meal list should agree with check-in
    warned = 'You are not scheduled for enough volunteer hours' in app.login(person).page
    assert warned == (dine_in == NO)
    assert dinein_verdict(app.login(sam), person) == dine_in


def test_food_manager_is_eligible(app, reggie, lunch, sam):
    faith = reggie.add(Person('Faith Foodmanager'))
    app.grant(faith, 'food manager')

    assert carryout_verdict(app, faith, lunch) == YES
    assert dinein_verdict(app.login(sam), faith) == YES


def test_vip_is_eligible(app, reggie, lunch, sam, amy):
    victoria = reggie.add(Person('Victoria Peabody'))

    added = app.login(amy).json('/add_vip', badge=victoria.badge_num)  # what the Add VIP button calls

    assert added['success'] and added['vips'] == [f'{victoria.badge_num}, Victoria Peabody']
    assert carryout_verdict(app, victoria, lunch) == YES
    assert dinein_verdict(app.login(sam), victoria) == YES


def test_removed_vip_is_not_eligible(app, reggie, lunch, sam, amy):
    victoria = reggie.add(Person('Victoria Peabody'))
    admin = app.login(amy)
    vip_list = admin.json('/add_vip', badge=victoria.badge_num)['vips']

    admin.get('/manage_vip', vip_list=vip_list[0])  # what "Remove selected VIP" sends

    assert admin.json('/add_vip', firstload='true')['vips'] == []
    assert carryout_verdict(app, victoria, lunch) == NO
    assert dinein_verdict(app.login(sam), victoria) == NO

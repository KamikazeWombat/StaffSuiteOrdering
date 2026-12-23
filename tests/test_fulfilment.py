"""Fulfilment: viewing, locking and completing a department's bundle."""
from types import SimpleNamespace

import pytest

from helpers.browser import FormError
from helpers.fake_reggie import DEPARTMENTS, Person, Shift
from helpers.steps import open_dept_bundle, open_fulfilment_bundle, order_meal


@pytest.fixture
def marketplace_orders(app, reggie, lunch, dana):
    """Three Marketplace orders: Valerie's is eligible, Victor's is not, William's is not but is DH approved."""
    valerie = reggie.add(Person('Valerie Volunteer', shifts=[Shift.during(lunch)]))
    victor = reggie.add(Person('Victor Volunteer', shifts=[Shift.after(lunch)]))
    william = reggie.add(Person('William Walkup'))
    order_meal(app.login(valerie), lunch, pickup_at='Marketplace', entree='Tofu', sides=['Rice', 'Salsa'])
    order_meal(app.login(victor), lunch, pickup_at='Marketplace', entree='Chicken')
    order_meal(app.login(william), lunch, pickup_at='Marketplace', entree='Chicken', sides=['Beans'])
    open_dept_bundle(app.login(dana), lunch, 'Marketplace').row('William Walkup').click('Approve')
    return SimpleNamespace(valerie=valerie, victor=victor, william=william)


def test_bundle_lists_only_eligible_or_approved_orders(app, lunch, sam, marketplace_orders):
    departments = app.login(sam).click('Fulfilment').row('Lunch').click('Select Meal')
    assert 'Total orders for all departments for this meal: 3' in departments

    bundle = departments.row('Marketplace').click('View Dept Orders')

    assert 'Tofu' in bundle.row('Valerie Volunteer') and 'Rice, Salsa' in bundle.row('Valerie Volunteer')
    assert 'Chicken' in bundle.row('William Walkup') and 'Beans' in bundle.row('William Walkup')
    assert 'Victor Volunteer' not in bundle


def test_locking_bundle_blocks_order_changes(app, reggie, lunch, sam, marketplace_orders):
    bundle = open_fulfilment_bundle(app.login(sam), lunch, 'Marketplace')

    locked = bundle.click('Lock orders for department')

    assert 'This order Bundle is now locked.' in locked and 'Orders locked!' in locked
    assert app.bundles()['Lunch', 'Marketplace'] == 'locked'
    assert all(order['locked'] for order in app.orders())

    # the order page still opens, but can't be submitted
    valerie_page = app.login(marketplace_orders.valerie).page.row('Lunch').click('Edit Existing Order')
    assert 'This order is locked for fulfilment' in valerie_page
    with pytest.raises(FormError, match='submit button is disabled'):
        valerie_page.form('save_order').submit()

    # and new orders for the department are refused
    laura = reggie.add(Person('Laura Latecomer', shifts=[Shift.during(lunch)]))
    result = order_meal(app.login(laura), lunch, pickup_at='Marketplace', entree='Chicken')
    assert "Your department's bundle has already been started by Staff Suite" in result
    assert 'Laura Latecomer' not in [order['who'] for order in app.orders()]


def test_unlocking_bundle(app, lunch, sam, marketplace_orders):
    locked = open_fulfilment_bundle(app.login(sam), lunch, 'Marketplace').click('Lock orders for department')

    unlocked = locked.click('Un-Lock orders for department')

    assert 'This order Bundle is now un-locked.' in unlocked
    assert app.bundles()['Lunch', 'Marketplace'] == 'open'
    assert not any(order['locked'] for order in app.orders())


def test_completing_bundle_notifies_department(app, lunch, sam, dana, outbox, marketplace_orders):
    contact = app.login(dana).click('Dept Contact Info').form('dept_id_dropdown')
    contact.select('dept_id_dropdown', 'Marketplace')
    details = contact.submit().form('slack_channel')
    details.fill(slack_channel='#marketplace-food', slack_contact='Dana Depthead', sms_contact='555-010-0199',
                 email_contact='marketplace@beepboop.com')
    details.submit()
    app.add_slack_user('dana.d', real_name='Dana Depthead')  # so her name can be turned into a ping
    bundle = open_fulfilment_bundle(app.login(sam), lunch, 'Marketplace')

    done = bundle.click('Lock orders for department').click('Mark Bundle Complete')

    assert 'This Bundle is now marked Complete.' in done
    assert app.bundles()['Lunch', 'Marketplace'] == 'complete'
    assert [sent['to'] for sent in outbox.slack] == ['#marketplace-food']
    message = outbox.slack[0]['message']
    assert ('Your food order bundle for Lunch for Marketplace is ready, please pickup from Staff Suite in Room 123'
            in message)
    assert message.rstrip().endswith('@dana.d')
    assert outbox.sms == [dict(to='555-010-0199', dept='Marketplace', meal='Lunch')]
    assert outbox.email == [dict(to='marketplace@beepboop.com', dept='Marketplace', meal='Lunch')]
    assert 'Remaining for all departments for this meal: 0' in done.click('Back to Department List')


def test_bundle_must_be_locked_before_completing(app, lunch, sam, outbox, marketplace_orders):
    bundle = open_fulfilment_bundle(app.login(sam), lunch, 'Marketplace')

    result = bundle.click('Mark Bundle Complete')

    assert 'The Bundle must be Locked before it can be marked Complete.' in result
    assert app.bundles()['Lunch', 'Marketplace'] == 'open'
    assert outbox.slack == [] and outbox.sms == [] and outbox.email == []


def test_complete_all_empty_departments(app, lunch, sam, outbox):
    departments = app.login(sam).click('Fulfilment').row('Lunch').click('Select Meal')

    departments.click('Lock & Complete all orderless / empty Depts')

    assert app.bundles() == {('Lunch', department): 'complete' for department in DEPARTMENTS}
    assert outbox.slack == []  # no orders, nothing to notify

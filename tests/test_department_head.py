"""Department head pages."""
import pytest

from helpers.browser import FormError
from helpers.fake_reggie import Person, Shift
from helpers.steps import fill_in_order, open_dept_bundle, order_meal


def test_dh_approves_and_unapproves_order(app, reggie, lunch, dana):
    valerie = reggie.add(Person('Valerie Volunteer', shifts=[Shift.during(lunch)]))
    victor = reggie.add(Person('Victor Volunteer', shifts=[Shift.after(lunch)]))
    order_meal(app.login(valerie), lunch, pickup_at='Marketplace', entree='Tofu')
    order_meal(app.login(victor), lunch, pickup_at='Marketplace', entree='Chicken')

    bundle = open_dept_bundle(app.login(dana), lunch, 'Marketplace')
    assert 'Eligible' in bundle.row('Valerie Volunteer') and 'Not Eligible' not in bundle.row('Valerie Volunteer')
    assert 'Not Eligible for Carryout' in bundle.row('Victor Volunteer')
    approved = bundle.row('Victor Volunteer').click('Approve')

    assert f'Approval added for {victor.badge_num}, Victor Volunteer' in approved
    assert 'DH Approved' in approved.row('Victor Volunteer')
    assert [(order['who'], order['approved']) for order in app.orders()] == [('Valerie Volunteer', False),
                                                                             ('Victor Volunteer', True)]

    undone = approved.row('Victor Volunteer').click('Remove Approval')

    assert 'DH Approved' not in undone.row('Victor Volunteer')
    assert [order['approved'] for order in app.orders()] == [False, False]


def test_dh_orders_for_someone_by_badge_number(app, reggie, lunch, dana):
    nancy = reggie.add(Person('Nancy Newbie'))  # has never logged in

    form = open_dept_bundle(app.login(dana), lunch, 'Marketplace').form('order_badge')
    form.select('order_department', 'Marketplace')
    form.fill(order_badge=nancy.badge_num)
    page = form.submit()
    assert f'Create/Edit Order for: {nancy.badge_num} Nancy Newbie' in page
    result = fill_in_order(page, entree='Chicken', sides=['Beans'])

    assert 'Succesfully saved order for badge' in result
    assert 'Nancy Newbie' in result  # back on the bundle page
    # orders placed by a DH are approved automatically
    assert app.orders() == [dict(who='Nancy Newbie', meal='Lunch', pickup_at='Marketplace', choices=['Chicken'],
                                 toppings=['Beans'], approved=True, locked=False)]


def test_dh_adds_food_manager(app, reggie, lunch, dana):
    frank = reggie.add(Person('Frank Foodmanager'))
    assert 'Dept Orders' not in app.login(frank).page

    form = open_dept_bundle(app.login(dana), lunch, 'Marketplace').form('food_manager')
    form.fill(food_manager=frank.badge_num)
    result = form.submit()

    assert 'Food Manager Succesfully Added' in result
    # applies from Frank's next login
    assert "Orders for this department's Bundle" in open_dept_bundle(app.login(frank), lunch, 'Marketplace')


def test_dh_sets_dept_contact_info(app, lunch, dana, outbox):
    choose = app.login(dana).click('Dept Contact Info').form('dept_id_dropdown')
    choose.select('dept_id_dropdown', 'Marketplace')
    form = choose.submit().form('slack_channel')
    form.fill(slack_channel='#marketplace-food', slack_contact='@dana', sms_contact='555-010-0199',
              email_contact='marketplace@beepboop.com')
    form.check(name='send_test')
    page = form.submit()

    saved = page.form('slack_channel')
    assert (saved['slack_channel'], saved['slack_contact'], saved['sms_contact'], saved['email_contact']) == \
        ('#marketplace-food', '@dana', '555-010-0199', 'marketplace@beepboop.com')
    # send_test sends a test message to each contact
    assert [sent['to'] for sent in outbox.slack] == ['#marketplace-food']
    assert 'this is a test message' in outbox.slack[0]['message'] and '@dana' in outbox.slack[0]['message']
    assert [sent['to'] for sent in outbox.sms] == ['555-010-0199']
    assert [sent['to'] for sent in outbox.email] == ['marketplace@beepboop.com']


def test_only_admin_can_disable_dept(app, reggie, lunch, dana, amy):
    valerie = reggie.add(Person('Valerie Volunteer', shifts=[Shift.during(lunch)]))
    victor = reggie.add(Person('Victor Volunteer', shifts=[Shift.during(lunch)]))

    def marketplace_contact(person):
        choose = app.login(person).click('Dept Contact Info').form('dept_id_dropdown')
        choose.select('dept_id_dropdown', 'Marketplace')
        return choose.submit().form('slack_channel')

    form = marketplace_contact(dana)
    form.check(name='dept_disabled')  # grayed out for DHs, so it isn't sent
    form.submit()
    assert 'Succesfully saved order' in order_meal(app.login(valerie), lunch, pickup_at='Marketplace', entree='Tofu')

    form = marketplace_contact(amy)
    form.check(name='dept_disabled')
    form.submit()
    with pytest.raises(FormError, match="option 'Marketplace'"):
        order_meal(app.login(victor), lunch, pickup_at='Marketplace', entree='Tofu')

    # a DH saving the contact info doesn't turn it back on
    marketplace_contact(dana).submit()
    with pytest.raises(FormError, match="option 'Marketplace'"):
        order_meal(app.login(victor), lunch, pickup_at='Marketplace', entree='Tofu')

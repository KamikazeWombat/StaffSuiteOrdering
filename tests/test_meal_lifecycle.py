"""One meal start to finish: admin creates it, volunteers order, the DH approves, Staff Suite locks and completes."""
from datetime import timedelta

from helpers.fake_reggie import Person, Shift
from helpers.steps import open_dept_bundle, open_fulfilment_bundle, order_meal, scan_badge


def test_meal_from_setup_to_pickup(app, reggie, outbox, amy, dana, sam):
    # admin creates the meal
    start, end = app.now() - timedelta(hours=1), app.now() + timedelta(hours=5)
    form = app.login(amy).click('Admin Meal List').click('Create Meal').form('meal_name')
    form.fill({
        'meal_name': 'Friday Dinner', 'description': 'Taco bar',
        'start_time': app.event_time(start), 'end_time': app.event_time(end), 'cutoff': app.event_time(start),
        'toggle1_title': 'Protein', 'toggle11': 'Chicken', 'toggle12': 'Tofu',
        'toppings1_title': 'Toppings', 'toppings11': 'Lettuce', 'toppings12': 'Salsa',
    })
    assert 'Meal succesfully added!' in form.submit()
    dinner = app.meal('Friday Dinner')

    # DH sets where Marketplace gets notified
    dana_browser = app.login(dana)
    choose = dana_browser.click('Dept Contact Info').form('dept_id_dropdown')
    choose.select('dept_id_dropdown', 'Marketplace')
    contact = choose.submit().form('slack_channel')
    contact.fill(slack_channel='#marketplace-food', slack_contact='@dana')
    contact.submit()

    # two volunteers order, only Valerie has a shift during dinner
    valerie = reggie.add(Person('Valerie Volunteer', shifts=[Shift.during(dinner)], weighted_hours=12))
    victor = reggie.add(Person('Victor Volunteer', shifts=[Shift.after(dinner)], weighted_hours=12))
    saved = order_meal(app.login(valerie), dinner, 'Marketplace', 'Tofu', ['Lettuce', 'Salsa'])
    assert 'Succesfully saved order' in saved
    saved = order_meal(app.login(victor), dinner, 'Marketplace', 'Chicken', ['Lettuce'])
    assert 'Succesfully saved order' in saved

    # DH approves Victor's order
    bundle = open_dept_bundle(dana_browser, dinner, 'Marketplace')
    assert 'Not Eligible for Carryout' in bundle.row('Victor Volunteer')
    assert 'DH Approved' in bundle.row('Victor Volunteer').click('Approve').row('Victor Volunteer')

    # Staff Suite sees both orders and locks the bundle
    sam_browser = app.login(sam)
    bundle = open_fulfilment_bundle(sam_browser, dinner, 'Marketplace')
    assert 'Tofu' in bundle.row('Valerie Volunteer') and 'Chicken' in bundle.row('Victor Volunteer')
    locked = bundle.click('Lock orders for department')
    assert all(order['locked'] for order in app.orders())

    # Valerie can't dine in while her carryout order is being made
    assert 'placed a delivery order' in scan_badge(sam_browser, valerie.badge_num)['reason']

    # completing the bundle notifies the department
    assert outbox.slack == []
    assert 'This Bundle is now marked Complete.' in locked.click('Mark Bundle Complete')
    assert [sent['to'] for sent in outbox.slack] == ['#marketplace-food']
    assert 'Your food order bundle for Friday Dinner for Marketplace is ready' in outbox.slack[0]['message']
    assert '@dana' in outbox.slack[0]['message']
    assert app.bundles()['Friday Dinner', 'Marketplace'] == 'complete'

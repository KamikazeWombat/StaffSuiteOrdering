"""Admin pages: meals, staffers, config."""
from datetime import timedelta

from helpers.fake_reggie import Person, Shift
from helpers.steps import NO, YES, dinein_verdict, order_meal


def test_create_meal_then_order_from_it(app, reggie, amy):
    start, end = app.now() - timedelta(hours=1), app.now() + timedelta(hours=5)

    form = app.login(amy).click('Admin Meal List').click('Create Meal').form('meal_name')
    form.fill({
        'meal_name': 'Friday Dinner',
        'description': 'Taco bar\nRice and beans',
        'start_time': app.event_time(start),  # entered in event time
        'end_time': app.event_time(end),
        'cutoff': app.event_time(start),
        'toggle1_title': 'Protein', 'toggle11': 'Chicken', 'toggle12': 'Tofu',
        'toppings1_title': 'Toppings', 'toppings11': 'Lettuce', 'toppings12': 'Salsa', 'toppings13': 'Cheese',
    })
    result = form.submit()

    assert 'Meal succesfully added!' in result
    assert 'Taco bar Rice and beans' in result.row('Friday Dinner')
    assert result.row('Friday Dinner').submit().form('meal_name')['description'] == 'Taco bar\nRice and beans'
    dinner = app.meal('Friday Dinner')
    assert (dinner.start, dinner.end) == (start, end)  # stored as UTC

    valerie = reggie.add(Person('Valerie Volunteer', shifts=[Shift.during(dinner)]))
    order_meal(app.login(valerie), dinner, pickup_at='Challenges', entree='Tofu', sides=['Lettuce', 'Cheese'])

    assert app.orders() == [dict(who='Valerie Volunteer', meal='Friday Dinner', pickup_at='Challenges',
                                 choices=['Tofu'], toppings=['Lettuce', 'Cheese'], approved=False, locked=False)]


def test_rename_meal_option_with_existing_orders(app, reggie, lunch, amy):
    valerie = reggie.add(Person('Valerie Volunteer', shifts=[Shift.during(lunch)]))
    order_meal(app.login(valerie), lunch, pickup_at='Marketplace', entree='Tofu', sides=['Rice'])

    form = app.login(amy).click('Admin Meal List').row('Lunch').submit().form('meal_name')  # the "Edit Meal" button
    form.replace('Tofu', 'Tofu (vegan)')
    result = form.submit()

    assert 'Meal succesfully updated!' in result
    assert app.orders()[0]['choices'] == ['Tofu (vegan)']
    assert (app.meal('Lunch').start, app.meal('Lunch').end) == (lunch.start, lunch.end)  # times not shifted by the save


def test_add_staffer_by_badge_number(app, reggie, amy):
    scott = reggie.add(Person('Scott Newstaffer', badge_type='Staff'))
    assert 'Fulfilment' not in app.login(scott).page

    form = app.login(amy).click('Config').form('staff_barcode')
    form.fill(staff_barcode=scott.badge_num)
    result = form.submit()

    assert 'Successfully saved config settings' in result
    assert 'Fulfilment' in app.login(scott).page
    assert 'Settings Config' in app.login(amy).click('Config')  # the admin list survived the save


def test_change_ss_hours(app, reggie, sam, amy):
    henry = reggie.add(Person('Henry Fourhours', weighted_hours=4))
    sam_browser = app.login(sam)
    assert dinein_verdict(sam_browser, henry) == NO

    form = app.login(amy).click('Config').form('ss_hours')
    form['ss_hours'] = 4
    form.submit()

    assert dinein_verdict(sam_browser, henry) == YES

"""Volunteer meal list and carryout orders."""
from helpers.fake_reggie import Person, Shift
from helpers.steps import fill_in_order, open_dept_bundle, open_fulfilment_bundle, order_meal


def test_order_with_shift_during_meal(app, reggie, lunch):
    valerie = reggie.add(Person('Valerie Volunteer', shifts=[Shift.during(lunch)]))
    browser = app.login(valerie)

    row = browser.page.row('Lunch')  # listed without clicking "Show all Meals"
    assert 'Eligible' in row and 'Not Eligible' not in row
    page = row.click('Create Order')
    assert f'Create/Edit Order for: {valerie.badge_num} Valerie Volunteer' in page
    assert 'You are not seen as automatically eligible' not in page
    result = fill_in_order(page, pickup_at='Marketplace', entree='Tofu', sides=['Rice', 'Salsa'])

    assert 'Succesfully saved order' in result
    assert 'Edit Existing Order' in result.row('Lunch')
    assert app.orders() == [dict(who='Valerie Volunteer', meal='Lunch', pickup_at='Marketplace', choices=['Tofu'],
                                 toppings=['Rice', 'Salsa'], approved=False, locked=False)]


def test_edit_then_delete_order(app, reggie, lunch):
    valerie = reggie.add(Person('Valerie Volunteer', shifts=[Shift.during(lunch)]))
    browser = app.login(valerie)
    order_meal(browser, lunch, pickup_at='Arcade', entree='Chicken', sides=['Rice'])

    page = browser.page.row('Lunch').click('Edit Existing Order')
    form = page.form('save_order')
    assert (form.selected('department'), form.chosen('toggle1'), form.checked()) == ('Arcade', 'Chicken', ['Rice'])
    fill_in_order(page, pickup_at='Consoles', entree='Tofu', sides=['Beans', 'Salsa'])

    assert app.orders() == [dict(who='Valerie Volunteer', meal='Lunch', pickup_at='Consoles', choices=['Tofu'],
                                 toppings=['Beans', 'Salsa'], approved=False, locked=False)]

    confirm = browser.page.row('Lunch').click('Edit Existing Order').click('Delete')
    result = confirm.form('confirm').submit()

    assert 'Order Deleted.' in result
    assert app.orders() == []


def test_order_without_shift_during_meal(app, reggie, lunch):
    victor = reggie.add(Person('Victor Volunteer', shifts=[Shift.after(lunch)], weighted_hours=12))
    browser = app.login(victor)

    assert browser.page.rows('Lunch') == []  # hidden until "Show all Meals"
    assert 'You are not signed up for any shifts that overlap with meal times' in browser.page
    row = browser.click('Show all Meals').row('Lunch')
    assert 'Not Eligible for Carryout' in row
    page = row.click('Create Order')
    assert 'You are not seen as automatically eligible to order for this meal' in page
    result = fill_in_order(page, pickup_at='Marketplace', entree='Chicken', sides=[])

    assert 'Succesfully saved order' in result  # saved, but needs DH approval
    assert 'Not Eligible for Carryout' in result.row('Lunch')
    assert app.orders() == [dict(who='Victor Volunteer', meal='Lunch', pickup_at='Marketplace', choices=['Chicken'],
                                 toppings=[], approved=False, locked=False)]


def test_login_with_no_shifts(app, reggie, lunch):
    """Reggie omits "shifts" for people who have none, which used to crash login."""
    nicole = reggie.add(Person('Nicole Noshifts'))
    assert 'shifts' not in nicole.to_reggie(full=True)

    page = app.login(nicole).page

    assert 'Meal and Order list for Nicole Noshifts' in page
    assert 'You are not scheduled for enough volunteer hours to be eligible for Staff Suite' in page


def test_allergies_shown_on_meal_list_and_order_page(app, reggie, lunch):
    alice = reggie.add(Person('Alice Allergy', shifts=[Shift.during(lunch)], allergies=['Vegan', 'Peanut'],
                           allergy_notes='Shellfish makes me very ill'))

    meal_list = app.login(alice).page
    order_page = meal_list.row('Lunch').click('Create Order')

    for page in (meal_list, order_page):
        assert 'Vegan' in page and 'Peanut' in page and 'Shellfish makes me very ill' in page


def test_order_before_badge_is_assigned(app, reggie, lunch):
    """Ordering opens before the event, but most volunteers have no badge number until they pick up their badge."""
    patrick = reggie.add(Person('Patrick Prereg', badge_num=None, shifts=[Shift.during(lunch)]))
    browser = app.login(patrick)

    assert 'Meal and Order list for Patrick Prereg' in browser.page
    order_meal(browser, lunch, pickup_at='Marketplace', entree='Tofu', sides=['Rice'])
    assert [order['who'] for order in app.orders()] == ['Patrick Prereg']

    patrick.badge_num = 2468  # badge picked up, logs in again
    row = app.login(patrick).page.row('Lunch')

    assert 'Eligible' in row and 'Not Eligible' not in row
    assert app.attendees() == {'Patrick Prereg': 2468}  # same record, badge number filled in


def test_eligible_before_badge_is_assigned(app, reggie, lunch, dana, sam):
    """With no badge number, shifts and allergies are looked up by public ID."""
    patrick = reggie.add(Person('Patrick Prereg', badge_num=None, shifts=[Shift.during(lunch)], weighted_hours=12,
                                allergies=['Vegan']))

    meal_list = app.login(patrick).page
    assert 'You are not scheduled for enough volunteer hours' not in meal_list
    assert 'Eligible' in meal_list.row('Lunch') and 'Not Eligible' not in meal_list.row('Lunch')
    order_page = meal_list.row('Lunch').click('Create Order')
    assert 'You are not seen as automatically eligible' not in order_page
    assert 'Vegan' in meal_list and 'Vegan' in order_page
    fill_in_order(order_page, pickup_at='Marketplace', entree='Tofu')

    # no DH approval needed
    row = open_dept_bundle(app.login(dana), lunch, 'Marketplace').row('Patrick Prereg')
    assert 'Eligible' in row and 'Not Eligible' not in row
    assert 'Tofu' in open_fulfilment_bundle(app.login(sam), lunch, 'Marketplace').row('Patrick Prereg')

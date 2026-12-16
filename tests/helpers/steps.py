"""Page flows shared by the tests."""
from helpers.browser import ServerError
from helpers.harness import LOCATION

YES, NO, BROKEN = 'yes', 'no', 'error page'


def order_meal(browser, meal, pickup_at, entree=None, sides=()):
    """Meal list -> Show all Meals -> Create Order -> submit."""
    page = browser.get('/staffer_meal_list').click('Show all Meals').row(meal.name).click('Create Order')
    return fill_in_order(page, pickup_at, entree, sides)


def fill_in_order(page, pickup_at=None, entree=None, sides=None):
    """Submit the order form on `page`. Arguments left as None keep whatever the form already has."""
    form = page.form('save_order')
    if pickup_at is not None:
        form.select('department', pickup_at)
    if entree is not None:
        form.choose('toggle1', entree)
    if sides is not None:
        for label in form.checked():
            form.uncheck(label)
        for label in sides:
            form.check(label)
    form.check(name='acknowledged')  # the allergen checkbox, required
    return form.submit()


def open_dept_bundle(browser, meal, department):
    """Dept Orders -> pick the department (DH view)."""
    form = browser.click('Dept Orders').form(meal_id=meal.id)
    form.select('dept_id', department)
    return form.submit()


def open_fulfilment_bundle(browser, meal, department):
    """Fulfilment -> Select Meal -> View Dept Orders (Staff Suite view)."""
    return browser.click('Fulfilment').row(meal.name).click('Select Meal').row(department).click('View Dept Orders')


def scan_badge(browser, badge, location=LOCATION):
    # the check-in page's JS sends + as "plussign"
    return browser.json('/checkin_badge', badge=str(badge).replace('+', 'plussign'), location=location)


def carryout_verdict(app, person, meal):
    """What the person's own meal list says for this meal: YES, NO, or BROKEN if the page errors."""
    try:
        row = app.login(person).click('Show all Meals').row(meal.name)
    except ServerError:
        return BROKEN
    assert 'Eligible' in row, f'no eligibility text in row: {row.text}'
    return NO if 'Not Eligible for Carryout' in row else YES


def dinein_verdict(staffer_browser, person):
    """Result of scanning the person's badge at check-in: YES, NO or BROKEN."""
    try:
        return YES if scan_badge(staffer_browser, person.badge_num)['success'] else NO
    except ServerError:
        return BROKEN

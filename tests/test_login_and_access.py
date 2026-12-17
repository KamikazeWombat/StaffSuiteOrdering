"""Login, logout, and which pages each role can open."""
import pytest

from helpers.fake_reggie import Person

# page -> roles that can open it
PAGES = {
    '/staffer_meal_list':    {'volunteer', 'department head', 'food manager', 'Staff Suite staffer', 'admin'},
    '/dept_order_selection': {'department head', 'food manager', 'admin'},
    '/dept_contact':         {'department head', 'food manager', 'Staff Suite staffer', 'admin'},
    '/ssf_meal_list':        {'Staff Suite staffer', 'admin'},
    '/dinein_checkin':       {'Staff Suite staffer', 'admin'},
    '/checkin_badge':        {'Staff Suite staffer', 'admin'},
    '/custom_label':         {'Staff Suite staffer', 'admin'},
    '/meal_setup_list':      {'admin'},
    '/manage_vip':           {'admin'},
    '/import_export':        {'admin'},
    '/config':               {'admin'},
}
ROLES = ['not logged in', 'volunteer', 'department head', 'food manager', 'Staff Suite staffer', 'admin']


def test_login(app, reggie):
    valerie = reggie.add(Person('Valerie Volunteer'))

    page = app.browser().login(valerie)

    assert page.path == '/staffer_meal_list'
    assert 'Meal and Order list for Valerie Volunteer' in page
    assert reggie.calls_to('attendee.login') == [
        ['Valerie', 'Volunteer', 'valerie.volunteer@beepboop.com', '20745']]
    assert app.attendees() == {'Valerie Volunteer': valerie.badge_num}


def test_login_with_wrong_details(app, reggie):
    reggie.add(Person('Valerie Volunteer'))
    browser = app.browser()

    form = browser.get('/login').form('first_name')
    form.fill(first_name='Valerie', last_name='Volunteer', email='not.her.email@beepboop.com', zip_code='20745')
    page = form.submit()

    assert page.path == '/login'
    assert 'No attendee found with matching information' in page
    assert browser.get('/staffer_meal_list').path == '/login'  # still logged out
    assert app.attendees() == {}


def test_logout(app, reggie):
    browser = app.login(reggie.add(Person('Valerie Volunteer')))

    page = browser.click('Logout')

    assert 'Succesfully logged out' in page
    assert browser.get('/staffer_meal_list').path == '/login'


def test_login_returns_to_requested_page(app, sam):
    browser = app.browser()

    login_page = browser.get('/dinein_checkin')
    assert login_page.path == '/login'
    page = browser.login(sam, page=login_page)

    assert page.path == '/dinein_checkin'


@pytest.mark.parametrize('role', ROLES)
def test_page_access_by_role(app, reggie, role):
    person = reggie.add(Person('Taylor Person', dept_head=(role == 'department head')))
    if role in ('food manager', 'Staff Suite staffer', 'admin'):
        app.grant(person, {'Staff Suite staffer': 'staffer'}.get(role, role))
    browser = app.browser() if role == 'not logged in' else app.login(person)

    opened = {page for page in PAGES if browser.get(page).path == page}

    assert opened == {page for page, allowed in PAGES.items() if role in allowed}

from datetime import timedelta

import pytest

from helpers.fake_reggie import Person
from helpers.harness import GUARD, TuberEatsApp


def pytest_addoption(parser):
    group = parser.getgroup('Tuber Eats')
    group.addoption('--live', action='store_true',
                    help='also check the real Reggie API against reggie_contract.py (read-only)')
    group.addoption('--live-config', default='devconfig.json',
                    help='config file with the Reggie URL and key for --live (default: devconfig.json)')
    group.addoption('--live-badge', action='append', type=int, default=[],
                    help='badge number for --live to check, can be repeated')


def pytest_collection_modifyitems(config, items):
    if not config.getoption('--live'):
        skip = pytest.mark.skip(reason='needs --live')
        for item in items:
            if 'live' in item.keywords:
                item.add_marker(skip)


@pytest.fixture(scope='session')
def running_app():
    app = TuberEatsApp.start()
    yield app
    app.stop()


@pytest.fixture
def app(running_app):
    """The running app, reset before each test."""
    running_app.reset()
    running_app.watch_connections()
    yield running_app
    leaked = running_app.leaked_connections()
    assert not GUARD.blocked, f'app tried to connect to {GUARD.blocked}'
    assert not leaked, (f'db connection not released by {sorted(set(leaked))}. Look for `session` being used '
                        'after session.close(), or a return without session.close().')


@pytest.fixture
def reggie(app):
    return app.reggie


@pytest.fixture
def outbox(app):
    return app.outbox


@pytest.fixture
def lunch(app):
    """A meal in progress: started 30 minutes ago, ends in 3 hours."""
    now = app.now()
    return app.create_meal('Lunch', start=now - timedelta(minutes=30), end=now + timedelta(hours=3),
                           choices={'Entree': ['Chicken', 'Tofu']}, toppings={'Sides': ['Rice', 'Beans', 'Salsa']})


@pytest.fixture
def sam(app, reggie):
    """Staff Suite staffer."""
    sam = reggie.add(Person('Sam Staffsuite', badge_type='Staff'))
    app.grant(sam, 'staffer')
    return sam


@pytest.fixture
def dana(app, reggie):
    """Department head."""
    return reggie.add(Person('Dana Depthead', badge_type='Staff', dept_head=True))


@pytest.fixture
def amy(app, reggie):
    """Admin."""
    amy = reggie.add(Person('Amy Admin', badge_type='Staff'))
    app.grant(amy, 'admin')
    return amy

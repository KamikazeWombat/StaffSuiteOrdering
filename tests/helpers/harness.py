"""
Starts the app for the tests.

It runs out of a temp folder with its own config, SQLite db and role files, and talks to the fake Reggie in
fake_reggie.py. Slack, SMS, email and webhooks go to an Outbox instead of being sent, and connections to
anything other than localhost are blocked. Startup follows main.py, minus the port 80 server and the Slack
events app (which needs a real token).
"""
import atexit
import contextlib
import copy
import gc
import json
import os
import shutil
import socket
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from helpers.browser import Browser
from helpers.fake_reggie import API_KEY, FakeReggie

REPO = Path(__file__).resolve().parents[2]
ROLE_FILES = {'admin': 'admin_list.cfg', 'super admin': 'super_admins.cfg', 'staffer': 'ss_staffer_list.cfg',
              'food manager': 'food_managers.cfg'}
LOCATION = 'Staff Suite'


class OutboundBlocked(ConnectionError):
    pass


class NetworkGuard:
    """Blocks connections to anything other than localhost."""

    def __init__(self):
        self.blocked = []
        self.allowed_hosts = set()
        self.allowed_ips = set()
        self._originals = None

    @staticmethod
    def _is_local(host):
        return host in ('', 'localhost', '::1', '0.0.0.0') or host.startswith('127.')

    def _refuse(self, host):
        self.blocked.append(host)
        raise OutboundBlocked(f'blocked connection to {host!r}, tests are localhost only')

    def install(self):
        if self._originals:
            return
        guard = self
        getaddrinfo, connect, connect_ex = socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex
        self._originals = (getaddrinfo, connect, connect_ex)

        def guarded_getaddrinfo(host, *args, **kwargs):
            name = host.decode() if isinstance(host, bytes) else host
            if name is None or guard._is_local(name):
                return getaddrinfo(host, *args, **kwargs)
            if name in guard.allowed_hosts:
                found = getaddrinfo(host, *args, **kwargs)
                guard.allowed_ips.update(info[4][0] for info in found)
                return found
            guard._refuse(name)

        def check(sock, address):
            if sock.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple):
                if not (guard._is_local(address[0]) or address[0] in guard.allowed_ips):
                    guard._refuse(address[0])

        def guarded_connect(sock, address):
            check(sock, address)
            return connect(sock, address)

        def guarded_connect_ex(sock, address):
            check(sock, address)
            return connect_ex(sock, address)

        socket.getaddrinfo = guarded_getaddrinfo
        socket.socket.connect = guarded_connect
        socket.socket.connect_ex = guarded_connect_ex

    def uninstall(self):
        if self._originals:
            socket.getaddrinfo, socket.socket.connect, socket.socket.connect_ex = self._originals
            self._originals = None

    @contextlib.contextmanager
    def allowing(self, host):
        """For the --live test."""
        self.allowed_hosts.add(host)
        try:
            yield
        finally:
            self.allowed_hosts.discard(host)
            self.allowed_ips.clear()


GUARD = NetworkGuard()


class Outbox:
    """Records what the app would have sent."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.slack = []     # {to, message}
        self.sms = []       # {to, dept, meal}
        self.email = []     # {to, dept, meal}
        self.webhooks = []  # {url, data}

    def post(self, url, data=None, *args, **kwargs):
        """Replaces requests.post in slack_bot."""
        if url.endswith('/chat.postMessage'):
            self.slack.append(dict(to=data['channel'], message=data['text']))
        return SimpleNamespace(text='{"ok": true}')

    def install(self, slack_bot, twilio_bot, aws_bot, shared_functions):
        def sms(phone_numbers, dept_name, meal_name):
            self.sms.append(dict(to=phone_numbers, dept=dept_name, meal=meal_name))
            return ''

        def email(recipients, dept_name, meal_name, test_message=False):
            self.email.append(dict(to=recipients, dept=dept_name, meal=meal_name))
            return ''

        def webhook(url, data):
            self.webhooks.append(dict(url=url, data=data))
            return ''

        slack_bot.requests = self  # it only uses requests.post
        twilio_bot.send_message = sms
        aws_bot.send_message = email
        shared_functions.send_webhook = webhook


class TuberEatsApp:
    """The running app, plus helpers for setting up data and reading the db."""

    @classmethod
    def start(cls):
        if 'webcode' in sys.modules or 'shared_functions' in sys.modules:
            raise RuntimeError('App modules were imported before the harness started. '
                               'Use the `app` fixture instead of importing them.')
        self = cls()
        self.sandbox = Path(tempfile.mkdtemp(prefix='tubereats-e2e-'))
        self.outbox = Outbox()
        self._browsers = []
        self._before = (os.getcwd(), list(sys.argv), os.environ.get('NO_PROXY'))
        os.environ['NO_PROXY'] = '127.0.0.1,localhost'
        GUARD.install()

        self.reggie = FakeReggie()
        self.reggie.start()

        with socket.socket() as probe:  # find a free port
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        self.url = f'http://127.0.0.1:{port}'

        secure = self.sandbox / 'secure'
        secure.mkdir()
        (self.sandbox / 'pdfs').mkdir()
        (secure / 'uber_auth.key').write_text(API_KEY)
        # dummy keys
        (secure / 'slack_auth.json').write_text(json.dumps({'token': 'xoxb-not-real', 'signing_secret': 'not-real'}))
        (secure / 'aws_auth.json').write_text(json.dumps({'aws_user': 'not-real', 'aws_authkey': 'not-real'}))
        (secure / 'twilio_auth.json').write_text(json.dumps({
            'twilio_account_sid': 'not-real', 'twilio_authkey': 'not-real', 'twilio_authsecret': 'not-real',
            'twilio_sendfrom': '+15555550100'}))
        self._config_file = self.sandbox / 'config.json'
        self._config_text = json.dumps({
            'api_endpoint': self.reggie.url,
            'uber_key_location': str(secure / 'uber_auth.key'),
            'slack_key_location': str(secure / 'slack_auth.json'),
            'aws_key_location': str(secure / 'aws_auth.json'),
            'twilio_key_location': str(secure / 'twilio_auth.json'),
            'db_config': {'db_type': 'sqlite', 'location': 'sqlite:///' + (self.sandbox / 'test.db').as_posix()},
            'local_print': 0,
            'remote_print': 0,
            'multi_select_count': 5,
            'radio_select_count': 3,
            'schedule_tolerance': 45,
            'date_format': '%m-%d-%Y %H:%M',
            'ss_hours': 12,
            'early_login_enabled': True,
            'room_location': 'Room 123',
            'location_url': 'http://example.invalid/where-is-staff-suite',
            'ss_url': 'http://example.invalid/staff-suite-info',
            'is_linux': os.name != 'nt',
            'cherrypy_global': {'server.socket_host': '127.0.0.1', 'server.socket_port': port},
            'cherrypy': {'/': {'tools.sessions.on': True},
                         '/pdfs': {'tools.staticdir.on': True, 'tools.staticdir.dir': './pdfs'},
                         '/static': {'tools.staticdir.on': True, 'tools.staticdir.dir': './static'}},
            'slackapp': {},
            'log_conf': {'version': 1, 'disable_existing_loggers': False},
        }, indent=2)
        self._config_file.write_text(self._config_text)
        for filename in ROLE_FILES.values():
            (self.sandbox / filename).write_text('')
        (self.sandbox / 'ss_location_list.cfg').write_text(LOCATION)

        # config.py reads sys.argv at import time, and the role files and pdfs/ are relative to the cwd
        os.chdir(self.sandbox)
        sys.argv = ['tubereats-tests', '-dev', '-config', str(self._config_file)]
        sys.path.insert(0, str(REPO))
        self._import_and_start()
        return self

    def _import_and_start(self):
        import cherrypy
        import jinja2
        import config as app_config
        import models
        import shared_functions
        import slack_bot
        import twilio_bot
        import aws_bot
        import webcode

        cfg = app_config.cfg
        if Path(app_config.__file__).resolve().parent != REPO or not cfg.api_endpoint.startswith('http://127.0.0.1:') \
                or self.sandbox.as_posix() not in cfg.db_config['location']:
            raise RuntimeError('app is not using the test sandbox')

        app_config.env.loader = jinja2.FileSystemLoader(str(REPO / 'templates'))  # the cwd is not the repo
        app_config.dec_base.metadata.create_all(bind=models.engine)  # models/__init__ doesn't import slack_user
        self.outbox.install(slack_bot, twilio_bot, aws_bot, shared_functions)

        self.cfg, self.c, self.models, self.sf = cfg, app_config.c, models, shared_functions
        self._tables = app_config.dec_base.metadata.sorted_tables
        self.Attendee = models.attendee.Attendee
        self.Checkin = models.checkin.Checkin
        self.Department = models.department.Department
        self.DeptOrder = models.dept_order.DeptOrder
        self.Ingredient = models.ingredient.Ingredient
        self.Meal = models.meal.Meal
        self.Order = models.order.Order
        self.SlackUser = models.slack_user.SlackUser

        # same steps as main.main()
        shared_functions.load_departments()
        cherrypy.config.update(cfg.cherrypy_global)
        cherrypy.config.update({'engine.autoreload.on': False, 'checker.on': False, 'log.screen': False,
                                'request.show_tracebacks': True})
        cherrypy.tree.mount(webcode.Root(), '/', cfg.cherrypy)
        cherrypy.engine.start()
        self._cherrypy = cherrypy
        self._cfg_at_start = copy.deepcopy(vars(cfg))

    def stop(self):
        self._cherrypy.engine.exit()
        self.reggie.stop()
        GUARD.uninstall()
        cwd, argv, no_proxy = self._before
        os.chdir(cwd)
        sys.argv[:] = argv
        if no_proxy is None:
            os.environ.pop('NO_PROXY', None)
        else:
            os.environ['NO_PROXY'] = no_proxy
        self._delete_sandbox()
        # Windows can't delete test.db while a connection is still open, so try again at exit
        atexit.register(self._delete_sandbox)

    def _delete_sandbox(self):
        gc.collect()
        self.models.engine.dispose()
        shutil.rmtree(self.sandbox, ignore_errors=True)

    def reset(self):
        """Empty db and Reggie, default config, no roles."""
        for browser in self._browsers:
            browser.close()
        self._browsers = []
        self.reggie.reset()
        self.outbox.clear()
        GUARD.blocked.clear()
        vars(self.cfg).clear()
        vars(self.cfg).update(copy.deepcopy(self._cfg_at_start))
        self._config_file.write_text(self._config_text)
        for filename in ROLE_FILES.values():
            (self.sandbox / filename).write_text('')
        (self.sandbox / 'ss_location_list.cfg').write_text(LOCATION)
        self.cfg.load_lists_from_disk()
        with self.db() as db:
            for table in reversed(self._tables):
                db.execute(table.delete())
        self.sf.load_departments()

    def watch_connections(self):
        """
        Track requests that finish with a db connection still checked out. gc stays off during a test,
        otherwise an unclosed session gets collected and the leak goes unnoticed.
        """
        gc.collect()
        gc.disable()
        self._leaked = []
        self._connections_out = self.models.engine.pool.checkedout()

    def _after_request(self, pages, status):
        out = self.models.engine.pool.checkedout()
        if out > self._connections_out:
            if status < 500:  # a 500 leaks too, but the error is already reported
                self._leaked.append(' -> '.join(pages))
            gc.collect()  # release it so the pool doesn't run out mid-test
            out = self.models.engine.pool.checkedout()
        self._connections_out = out

    def leaked_connections(self):
        """Stop tracking and return the paths that leaked."""
        gc.enable()
        gc.collect()
        leaked, self._leaked = self._leaked, []
        return leaked

    def browser(self):
        browser = Browser(self.url, after_each_request=self._after_request)
        self._browsers.append(browser)
        return browser

    def login(self, person):
        """A new browser, logged in as person."""
        browser = self.browser()
        page = browser.login(person)
        assert page.path != '/login', f'login failed for {person}: {page.text}'
        return browser

    def grant(self, person, role):
        """role: 'admin', 'super admin', 'staffer' or 'food manager'. Applies from the person's next login."""
        path = self.sandbox / ROLE_FILES[role]
        ids = [line for line in path.read_text().replace('\n', '').split(',') if line]
        path.write_text(',\n'.join(ids + [person.public_id]))
        self.cfg.load_lists_from_disk()

    @contextlib.contextmanager
    def db(self):
        session = self.models.new_sesh()
        try:
            yield session
            session.commit()
        finally:
            session.close()

    def now(self):
        """Naive UTC to the minute, like the times in the db."""
        return self.sf.now_utc().replace(second=0, microsecond=0)

    def event_time(self, utc_time):
        """Naive UTC -> event-local string for a datetime-local input."""
        import pytz
        return pytz.utc.localize(utc_time).astimezone(self.c.EVENT_TIMEZONE).strftime('%Y-%m-%dT%H:%M')

    def create_meal(self, name, start, end, choices=None, toppings=None):
        """
        Insert a meal directly.
        choices:  {'Entree': ['Chicken', 'Tofu']}        toggles (radio), up to 4
        toppings: {'Sides': ['Rice', 'Beans', 'Salsa']}  toppings (checkbox), up to 2
        """
        with self.db() as db:
            def group(labels):
                ids = []
                for position, label in enumerate(labels, start=1):
                    ingredient = self.Ingredient(label=label, description='', sort_by=position * 5)
                    db.add(ingredient)
                    db.flush()
                    ids.append(str(ingredient.id))
                return ','.join(ids)

            meal = self.Meal(meal_name=name, start_time=start, end_time=end, cutoff=start,
                             description=f'{name} for the tests', detail_link='')
            for slot, kind, groups in ((4, 'toggle', choices or {}), (2, 'toppings', toppings or {})):
                titles = list(groups) + [''] * (slot - len(groups))
                for number, title in enumerate(titles, start=1):
                    setattr(meal, f'{kind}{number}_title', title)
                    setattr(meal, f'{kind}{number}', group(groups[title]) if title else '')
            db.add(meal)
            db.flush()
            return SimpleNamespace(id=meal.id, name=name, start=start, end=end)

    def add_slack_user(self, name, real_name):
        """Adds a row to the cached slackuser table."""
        with self.db() as db:
            db.add(self.SlackUser(id=f'U{name}', name=name, display_name=real_name, real_name=real_name))

    def meal(self, name):
        """Look up an existing meal by name."""
        with self.db() as db:
            meal = db.query(self.Meal).filter_by(meal_name=name).one()
            return SimpleNamespace(id=meal.id, name=name, start=meal.start_time, end=meal.end_time)

    def orders(self):
        """All orders, with ingredient ids resolved to labels."""
        with self.db() as db:
            labels = {str(i.id): i.label for i in db.query(self.Ingredient)}

            def names(*id_lists):
                return [labels[i] for ids in id_lists for i in (ids or '').split(',') if i]

            return [dict(who=order.attendee.full_name,
                         meal=order.meal.meal_name,
                         pickup_at=order.department.name,
                         choices=names(order.toggle1, order.toggle2, order.toggle3, order.toggle4),
                         toppings=names(order.toppings1, order.toppings2),
                         approved=bool(order.overridden),
                         locked=bool(order.locked))
                    for order in db.query(self.Order).order_by(self.Order.id)]

    def bundles(self):
        """
        {(meal, department): 'open' | 'locked' | 'complete'}. A bundle only exists once a page has asked for it
        (the fulfilment department list creates one for every department).
        """
        with self.db() as db:
            meals = {m.id: m.meal_name for m in db.query(self.Meal)}
            depts = {d.id: d.name for d in db.query(self.Department)}
            return {(meals[b.meal_id], depts[b.dept_id]): 'complete' if b.completed else 'locked' if b.started else 'open'
                    for b in db.query(self.DeptOrder)}

    def checkins(self):
        """All check-ins, oldest first."""
        with self.db() as db:
            return [dict(who=checkin.attendee.full_name,
                         meal=checkin.meal.meal_name if checkin.meal else None,
                         repeat=str(checkin.duplicate).lower() in ('1', 'true'))
                    for checkin in db.query(self.Checkin).order_by(self.Checkin.id)]

    def attendees(self):
        """{full_name: badge_num}"""
        with self.db() as db:
            people = db.query(self.Attendee).all()
            assert len({p.full_name for p in people}) == len(people), 'duplicate attendee rows'
            return {p.full_name: p.badge_num for p in people}

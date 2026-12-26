"""
Fake Reggie (Ubersystem) JSON-RPC server for the tests.

The response layouts were copied from the 2027 dev Reggie (super.dev.magevent.net) in December 2026.
reggie_contract.py lists the fields the app actually reads. If Reggie changes, update both.
"""
import copy
import itertools
import json
import threading
import uuid
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

API_KEY = '00000000-0000-4000-8000-000000000001'
DEPARTMENTS = ('Marketplace', 'Registration', 'Test Department', 'Consoles', 'Arcade', 'Challenges', 'TechOps')
TIME_FORMAT = '%Y-%m-%dT%H:%M:%S+00:00'
AUTO = object()

_badge_numbers = itertools.count(1001)


class Shift:
    """A shift on someone's schedule. `start` is naive UTC, like the times in the app's db."""

    def __init__(self, start, minutes, extra15=False, weight=1.0):
        self.start = start
        self.minutes = minutes
        self.extra15 = extra15
        self.weight = weight

    @classmethod
    def during(cls, meal, minutes=120):
        """Starts 30 minutes into the meal."""
        return cls(meal.start + timedelta(minutes=30), minutes)

    @classmethod
    def into(cls, meal):
        """Starts an hour before the meal and ends two hours into it."""
        return cls(meal.start - timedelta(hours=1), 180)

    @classmethod
    def around(cls, meal):
        """Four hours, starting before the meal and ending after it."""
        spare = timedelta(minutes=240) - (meal.end - meal.start)
        assert spare > timedelta(0), 'meal is longer than the shift'
        return cls(meal.start - spare / 2, 240)

    @classmethod
    def after(cls, meal, minutes=240):
        """Starts three hours after the meal ends."""
        return cls(meal.end + timedelta(hours=3), minutes)

    def to_reggie(self):
        return {
            '_model': 'Shift',
            'id': str(uuid.uuid4()),
            'worked': 176686787,
            'worked_label': 'SELECT A STATUS',
            'job': {
                '_model': 'Job',
                'id': str(uuid.uuid4()),
                'name': 'Test Job',
                'description': '',
                'department_id': str(uuid.uuid4()),
                'start_time': self.start.strftime(TIME_FORMAT),
                'end_time': (self.start + timedelta(minutes=self.minutes)).strftime(TIME_FORMAT),
                'extra15': self.extra15,
                'weight': self.weight,
                'slots': 1,
                'visibility': 0,
                'all_roles_required': True,
                'job_template_id': None,
                'created': '2026-11-01T12:00:00.000000+00:00',
                'last_updated': '2026-11-01T12:00:00.000000+00:00',
                'external_id': {},
                'last_synced': {},
            },
        }


class Person:
    """
    An attendee in the fake Reggie.

        Person('Valerie Volunteer', shifts=[Shift.during(lunch)])
        Person('Patrick Prereg', badge_num=None)    # no badge assigned yet

    badge_type is Reggie's badge_type_label ('Attendee', 'Staff', 'Guest', 'Contractor').
    weighted_hours defaults to the total of their shifts.
    """

    def __init__(self, name, badge_num=AUTO, badge_type='Attendee', dept_head=False, shifts=(), weighted_hours=None,
                 worked_hours=0.0, allergies=(), allergy_notes='', zip_code='20745'):
        self.first_name, _, last = name.partition(' ')
        self.last_name = last or 'Tester'
        self.full_name = f'{self.first_name} {self.last_name}'
        self.email = f'{self.first_name}.{self.last_name}@beepboop.com'.replace(' ', '').lower()
        self.zip_code = zip_code
        self.badge_num = next(_badge_numbers) if badge_num is AUTO else badge_num
        self.badge_type = badge_type
        self.dept_head = dept_head
        self.shifts = list(shifts)
        self.weighted_hours = weighted_hours
        self.worked_hours = worked_hours
        self.allergies = list(allergies)
        self.allergy_notes = allergy_notes
        self.public_id = str(uuid.uuid4())
        self.reggie_id = str(uuid.uuid4())  # "id" in the record

    def __repr__(self):
        return f'<{self.full_name}, badge {self.badge_num}>'

    def to_reggie(self, full=False):
        """The record that attendee.login, lookup and search return."""
        record = {
            '_model': 'Attendee',
            'id': self.reggie_id,
            'public_id': self.public_id,
            'full_name': self.full_name,
            'first_name': self.first_name,
            'last_name': self.last_name,
            'legal_name': '',
            'email': self.email,
            'zip_code': self.zip_code,
            'cellphone': '',
            'ec_name': '',
            'ec_phone': '',
            'address1': '',
            'address2': '',
            'city': '',
            'region': '',
            'country': '',
            'badge_num': self.badge_num,
            'badge_printed_name': '',
            'badge_status_label': 'Complete',
            'badge_type_label': self.badge_type,
            'ribbon_labels': ['Department Head'] if self.dept_head else [],
            'checked_in': None,
            'amount_unpaid': 0,
            'donation_tier': 0,
            'donation_tier_label': 'No thanks',
            'staffing': bool(self.shifts or self.dept_head or self.badge_type == 'Staff'),
            'is_dept_head': self.dept_head,
        }
        if full:
            hours = self.weighted_hours
            if hours is None:
                hours = sum(shift.minutes / 60 * shift.weight for shift in self.shifts)
            record.update({
                'assigned_depts_labels': [],
                'group': None,
                'weighted_hours': float(hours),
                'worked_hours': float(self.worked_hours),
                # nobody on dev had any to copy, so the layout below comes from how the app reads it
                'food_restrictions': None,
            })
            if self.allergies or self.allergy_notes:
                record['food_restrictions'] = {'standard_labels': list(self.allergies), 'freeform': self.allergy_notes}
            if self.shifts:  # Reggie leaves the key out when there are none
                record['shifts'] = [shift.to_reggie() for shift in self.shifts]
        return record


def without(path):
    """For change_attendees(): removes a field from every record. Dotted paths work: 'shifts.job.end_time'."""
    def remove(node, keys):
        if isinstance(node, list):
            for item in node:
                remove(item, keys)
        elif isinstance(node, dict):
            if len(keys) == 1:
                node.pop(keys[0], None)
            elif keys[0] in node:
                remove(node[keys[0]], keys[1:])

    return lambda record: remove(record, path.split('.'))


class _NotFound(Exception):
    pass


class FakeReggie:
    def __init__(self):
        self._lock = threading.RLock()
        self._server = None
        self._methods = {
            'config.info': self._config_info,
            'dept.list': self._dept_list,
            'dept.jobs': self._dept_jobs,
            'attendee.login': self._login,
            'attendee.lookup': self._lookup,
            'attendee.search': self._search,
            'barcode.lookup_badge_number_from_barcode': self._barcode,
        }
        self.reset()

    def reset(self):
        with self._lock:
            self.people = []
            self.barcodes = {}  # '~barcode' -> badge number
            self.departments = {str(uuid.uuid5(uuid.NAMESPACE_DNS, name)): name for name in DEPARTMENTS}
            self.calls = []  # (method, params) of every request
            self._attendee_changes = []
            self._response_changes = {}

    def add(self, person):
        with self._lock:
            self.people.append(person)
        return person

    def change_attendees(self, change):
        """`change(record)` is called on every attendee record before it is sent, and edits it in place."""
        with self._lock:
            self._attendee_changes.append(change)

    def change_response(self, method, change):
        """Same, but for the whole result of one method, e.g. 'attendee.search'."""
        with self._lock:
            self._response_changes.setdefault(method, []).append(change)

    def calls_to(self, method):
        return [params for called, params in self.calls if called == method]

    @property
    def url(self):
        host, port = self._server.server_address[:2]
        return f'http://{host}:{port}/jsonrpc/'

    def start(self):
        reggie = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                try:
                    request = json.loads(raw or b'{}')
                except ValueError:
                    request = {}
                status, answer = reggie.answer(request.get('method'), request.get('params'),
                                               self.headers.get('X-Auth-Token'))
                body = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, name='fake-reggie', daemon=True).start()

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def answer(self, method, params=None, token=API_KEY):
        """Returns (status, body). Status codes and error messages are the ones the real Reggie sends."""
        with self._lock:
            self.calls.append((method, copy.deepcopy(params)))
            if token != API_KEY:
                return 403, _error(f'Invalid auth token, badly formed hexadecimal UUID string: {token}')
            if method not in self._methods:
                return 500, _error(f'No module {str(method).split(".")[0]}', code=-32601)
            try:
                result = self._methods[method](params)
            except _NotFound as problem:
                return 404, _error(str(problem))
            for change in self._response_changes.get(method, []):
                result = _changed(change, result)
            return 200, {'jsonrpc': '2.0', 'id': None, 'result': result}

    def _record(self, person, full=False):
        record = person.to_reggie(full)
        for change in self._attendee_changes:
            record = _changed(change, record)
        return record

    def _config_info(self, params):
        return {
            'API_VERSION': '1.0',
            'EVENT_NAME': 'MAGFest',
            'EVENT_YEAR': '2027',
            'YEAR': '2027',
            'ORGANIZATION_NAME': 'MAGFest INC',
            'EVENT_TIMEZONE': 'US/Eastern',
            'EPOCH': '2027-01-07 08:00:00.000000',
            'ESCHATON': '2027-01-10 18:00:00.000000',
            'URL_ROOT': 'http://reggie.invalid/',
            'URL_BASE': 'http://reggie.invalid/uber',
            'PATH': '/uber',
            'AT_THE_CON': False,
            'POST_CON': False,
        }

    def _dept_list(self, params):
        return dict(self.departments)

    def _dept_jobs(self, params):
        dept_id = params['department_id']
        return {'_model': 'Department', 'id': dept_id, 'name': self.departments.get(dept_id, ''), 'description': '',
                'jobs': []}

    def _login(self, params):
        first, last, email, zip_code = (str(value).strip().lower() for value in params)
        matches = [p for p in self.people
                   if (p.first_name.lower(), p.last_name.lower(), p.email.lower(), p.zip_code) == (first, last, email, zip_code)]
        if not matches:
            raise _NotFound('No attendee found with matching information')
        if len(matches) > 1:
            raise _NotFound('found more than one attendee with matching information?')
        return self._record(matches[0])

    def _lookup(self, params):
        badge_num, full = params[0], len(params) > 1 and bool(params[1])
        matches = [p for p in self.people if p.badge_num is not None and str(p.badge_num) == str(badge_num)]
        if not matches:
            raise _NotFound(f'No attendee found with badge #{badge_num}')
        return self._record(matches[0], full)

    def _search(self, params):
        query, full = str(params[0]).strip().lower(), len(params) > 1 and bool(params[1])
        return [self._record(p, full) for p in self.people
                if query in (p.public_id, str(p.badge_num)) or query in p.full_name.lower() or query in p.email]

    def _barcode(self, params):
        if params[0] not in self.barcodes:
            raise _NotFound(f"Couldn't look up barcode value: barcode validation error: "
                            f"invalid format for barcode: {params[0]}")
        return {'badge_num': self.barcodes[params[0]]}


def _error(message, code=-32603):
    return {'jsonrpc': '2.0', 'id': None, 'error': {'code': code, 'message': message}}


def _changed(change, value):
    replacement = change(value)
    return value if replacement is None else replacement

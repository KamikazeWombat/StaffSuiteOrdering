"""
The parts of Reggie's API responses that the app reads. Anything else Reggie sends is ignored.

Checked against the fake Reggie in test_reggie_changes.py and, with --live, against the real one.

    str / bool / int     required, of that type
    (int, None)          either
    Optional(...)        key may be missing
    [ ... ]              list of these
    { ... }              dict with these keys
"""
from dateutil.parser import parse
import pytz

NUMBER = (int, float)


class Optional:
    def __init__(self, spec):
        self.spec = spec


def timestamp(value):
    try:
        parse(value)
    except (TypeError, ValueError, OverflowError):
        return f'is not a timestamp: {value!r}'


def timezone_name(value):
    if value == 'US/Eastern':  # config.py swaps this for America/New_York
        return
    try:
        pytz.timezone(value)
    except Exception:
        return f'is not a timezone name: {value!r}'


def names_by_id(value):
    if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()):
        return 'should be {department id: name}'


# attendee.login, attendee.lookup and attendee.search all return this
ATTENDEE = {
    'public_id': str,
    'id': str,                 # used in the link to their food restrictions
    'badge_num': (int, None),  # None until Reg assigns one
    'full_name': str,
    'badge_type_label': str,
    'is_dept_head': Optional(bool),  # used to be sent only when true
}

# added when lookup/search are called with full=True
ATTENDEE_FULL = dict(ATTENDEE, **{
    'worked_hours': NUMBER,
    'weighted_hours': NUMBER,
    'food_restrictions': Optional((None, {'standard_labels': [str], 'freeform': str})),
    # left out when they have no shifts
    'shifts': Optional([{
        'job': {
            'start_time': timestamp,
            'end_time': timestamp,  # Reggie sent duration instead in late 2026, by mistake
            'extra15': bool,
        },
    }]),
})

CONTRACT = {
    'config.info': {
        'EVENT_NAME': str,
        'EVENT_YEAR': (str, int),
        'URL_ROOT': str,
        'EVENT_TIMEZONE': timezone_name,
        'EPOCH': timestamp,
    },
    'dept.list': names_by_id,
    'attendee.login': ATTENDEE,
    'attendee.lookup': ATTENDEE,
    'attendee.lookup (full)': ATTENDEE_FULL,
    'attendee.search': [ATTENDEE],
    'attendee.search (full)': [ATTENDEE_FULL],
    'barcode.lookup_badge_number_from_barcode': {'badge_num': int},
    'error': {'message': str},
}


def problems(spec, value, where=''):
    """Check value against spec. Returns a list of problems, empty if it matches."""
    if isinstance(spec, Optional):
        spec = spec.spec
    if isinstance(spec, tuple):
        if any(not problems(choice, value, where) for choice in spec):
            return []
        return [f'{where} should be {_describe(spec)}, got {_kind(value)}']
    if spec is None:
        return [] if value is None else [f'{where} should be null, got {_kind(value)}']
    if isinstance(spec, dict):
        if not isinstance(value, dict):
            return [f'{where or "response"} should be a dict, got {_kind(value)}']
        found = []
        for field, expected in spec.items():
            path = f'{where}.{field}' if where else field
            if field in value:
                found += problems(expected, value[field], path)
            elif not isinstance(expected, Optional):
                found.append(f'{path} is missing')
        return found
    if isinstance(spec, list):
        if not isinstance(value, list):
            return [f'{where or "response"} should be a list, got {_kind(value)}']
        found = []
        for index, item in enumerate(value):
            found += problems(spec[0], item, f'{where}[{index}]')
        return found
    if isinstance(spec, type):
        fits = isinstance(value, spec) and not (isinstance(value, bool) and spec is not bool)
        return [] if fits else [f'{where} should be {_describe(spec)}, got {_kind(value)}']
    complaint = spec(value)
    return [f'{where or "response"} {complaint}'] if complaint else []


def _describe(spec):
    if isinstance(spec, tuple):
        return ' or '.join(_describe(choice) for choice in spec)
    if spec is None:
        return 'null'
    if isinstance(spec, (dict, list)):
        return type(spec).__name__
    return spec.__name__


def _kind(value):
    return 'null' if value is None else type(value).__name__

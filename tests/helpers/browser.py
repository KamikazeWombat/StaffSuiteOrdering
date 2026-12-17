"""
Minimal browser for the tests (requests + HTMLParser). Keeps cookies, follows redirects, and works with the
forms and links that are actually on the page.

    browser = app.login(valerie)
    page = browser.click('Show all Meals').row('Lunch').click('Create Order')
    form = page.form('save_order')
    form.select('department', 'Marketplace')
    form.choose('toggle1', 'Tofu')
    form.check('Rice')
    result = form.submit()

No JavaScript. /checkin_badge and /add_vip are called directly with browser.json().
"""
import html
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlsplit

import requests

TEXT_BOXES = ('text', 'hidden', 'number', 'email', 'datetime-local', 'password', 'search', 'tel', 'url', 'textarea')


class ServerError(Exception):
    """4xx/5xx response. The message includes the CherryPy traceback when there is one."""

    def __init__(self, status, url, body):
        self.status = status
        self.url = url
        traceback = re.search(r'<pre id="traceback">(.*?)</pre>', body, re.S)
        self.detail = html.unescape(traceback.group(1)).strip() if traceback else body[:2000]
        super().__init__(f'HTTP {status} from {url}\n{self.detail}')


class FormError(AssertionError):
    """A field or link that isn't on the page, or a submit that a browser would block."""


def _squash(text):
    return ' '.join(text.split())


def _one(matches, what, choices):
    if len(matches) == 1:
        return matches[0]
    found = 'none' if not matches else f'{len(matches)} of them'
    raise FormError(f'Expected exactly one {what} but found {found}. On the page: {choices}')


class Field:
    def __init__(self, kind, name, value=None, checked=False, disabled=False, required=False):
        self.kind = kind
        self.name = name
        self.value = value
        self.checked = checked
        self.disabled = disabled
        self.required = required
        self.label = ''    # text of the <label> around it
        self.options = []  # for a <select>: [value, text, selected]


class Link:
    def __init__(self, href):
        self.href = href
        self.chunks = []
        self.text = ''


class Form:
    """A <form>. The list pages wrap each row in its own form, so this is also what Page.row() returns."""

    def __init__(self, page, action):
        self.page = page
        self.action = action
        self.fields = []
        self.links = []
        self.submit_disabled = False
        self.chunks = []

    @property
    def text(self):
        return _squash(' '.join(self.chunks))

    def __contains__(self, snippet):
        return snippet in self.text

    def __repr__(self):
        return f'<Form on {self.page.path}: "{self.text[:300]}">'

    def _field(self, name, kinds=None):
        matches = [f for f in self.fields if f.name == name and (kinds is None or f.kind in kinds)]
        return _one(matches, f'field named {name!r}', sorted({f.name for f in self.fields if f.name}))

    def __getitem__(self, name):
        return self._field(name, TEXT_BOXES).value

    def __setitem__(self, name, value):
        self._field(name, TEXT_BOXES).value = str(value)

    def fill(self, values=None, **more):
        """form.fill(order_badge=1005) or form.fill({'toggle11': 'Chicken'})"""
        for name, value in dict(values or {}, **more).items():
            self[name] = value

    def replace(self, old, new):
        """Set the text input whose value is `old` to `new`."""
        matches = [f for f in self.fields if f.kind in TEXT_BOXES and f.kind != 'hidden' and f.value == old]
        _one(matches, f'text box containing {old!r}', [f.value for f in self.fields if f.kind == 'text']).value = new

    def _by_label(self, kind, label, name=None):
        candidates = [f for f in self.fields if f.kind == kind and (name is None or f.name == name)]
        if label is None:
            return _one(candidates, f'{kind} named {name!r}', [f.name for f in self.fields if f.kind == kind])
        # 'Tofu' matches the label 'Tofu' and also 'Tofu - description'
        matches = [f for f in candidates if f.label == label] or \
                  [f for f in candidates if f.label.startswith(label + ' ')]
        return _one(matches, f'{kind} labeled {label!r}', [f.label for f in candidates])

    def choose(self, name, label):
        """Select a radio button by its label."""
        chosen = self._by_label('radio', label, name)
        for field in self.fields:
            if field.kind == 'radio' and field.name == name:
                field.checked = field is chosen

    def chosen(self, name):
        """Label of the selected radio button, or None."""
        picked = [f.label for f in self.fields if f.kind == 'radio' and f.name == name and f.checked]
        return picked[0] if picked else None

    def check(self, label=None, name=None):
        """By label, or by field name: form.check(name='acknowledged')."""
        self._by_label('checkbox', label, name).checked = True

    def uncheck(self, label=None, name=None):
        self._by_label('checkbox', label, name).checked = False

    def checked(self):
        return [f.label for f in self.fields if f.kind == 'checkbox' and f.checked]

    def select(self, name, label):
        """Pick a <select> option by its text."""
        field = self._field(name, ('select',))
        _one([o for o in field.options if o[1] == label], f'option {label!r} in {name!r}', [o[1] for o in field.options])
        for option in field.options:
            option[2] = option[1] == label

    def selected(self, name):
        field = self._field(name, ('select',))
        picked = [o for o in field.options if o[2]] or field.options[:1]
        return picked[0][1] if picked else None

    def click(self, text):
        """Follow a link inside this form/row."""
        links = [link for link in self.links if link.text == text]
        return self.page.browser.open(_one(links, f'link {text!r} in this row', [l.text for l in self.links]).href)

    def submit(self):
        """Submit as GET (every form in the app is one) and return the resulting page."""
        if self.submit_disabled:
            raise FormError(f'submit button is disabled: {self!r}')
        pairs = []
        seen_radio_groups = {}
        for field in self.fields:
            if not field.name or field.disabled:
                continue
            if field.kind == 'radio':
                seen_radio_groups.setdefault(field.name, [False, False])
                seen_radio_groups[field.name][0] |= field.required
                seen_radio_groups[field.name][1] |= field.checked
            if field.kind in ('checkbox', 'radio'):
                if field.checked:
                    pairs.append((field.name, 'on' if field.value is None else field.value))
                elif field.required and field.kind == 'checkbox':
                    raise FormError(f'required checkbox {field.name!r} is not checked')
            elif field.kind == 'select':
                picked = [o for o in field.options if o[2]] or field.options[:1]
                value = picked[0][0] if picked else ''
                if field.required and not value:
                    raise FormError(f'nothing selected for required field {field.name!r}')
                pairs.append((field.name, value))
            elif field.kind in TEXT_BOXES:
                if field.required and not field.value:
                    raise FormError(f'required field {field.name!r} is empty')
                pairs.append((field.name, field.value or ''))
        for name, (required, checked) in seen_radio_groups.items():
            if required and not checked:
                raise FormError(f'nothing chosen for required radio group {name!r}')
        target = urljoin(self.page.url.split('?')[0], self.action) if self.action else self.page.url.split('?')[0]
        return self.page.browser.open(target, pairs)


class Page:
    """A parsed response. `'some text' in page` checks the visible text."""

    def __init__(self, browser, response):
        self.browser = browser
        self.url = response.url
        self.status = response.status_code
        self.html = response.text
        parts = urlsplit(self.url)
        self.path = parts.path
        self.query = {key: values[-1] for key, values in parse_qs(parts.query).items()}
        self.title = ''
        self.forms = []
        self.links = []
        self.chunks = []
        parser = _PageParser(self)
        parser.feed(self.html)
        parser.close()
        self.text = _squash(' '.join(self.chunks))

    def __contains__(self, snippet):
        return snippet in self.text

    def __repr__(self):
        return f'<Page {self.path}: "{self.text[:600]}">'

    def form(self, *having, **having_values):
        """The form with these fields, e.g. page.form('save_order'), or with a field value: page.form(meal_id=3)."""
        def fits(form):
            names = {f.name for f in form.fields}
            values = {(f.name, f.value) for f in form.fields}
            return all(name in names for name in having) and \
                all((name, str(value)) in values for name, value in having_values.items())

        wanted = ', '.join(list(having) + [f'{k}={v}' for k, v in having_values.items()]) or 'any fields'
        return _one([form for form in self.forms if fits(form)], f'form with {wanted}',
                    [sorted({f.name for f in form.fields if f.name}) for form in self.forms])

    def row(self, *snippets):
        """The row (form) whose text contains all the snippets."""
        matches = [form for form in self.forms if all(snippet in form.text for snippet in snippets)]
        return _one(matches, f'row containing {snippets}', [form.text[:80] for form in self.forms])

    def rows(self, *snippets):
        return [form for form in self.forms if all(snippet in form.text for snippet in snippets)]

    def click(self, text):
        """Follow the link with this text. If there are several, use page.row(...).click(...)."""
        links = [link for link in self.links if link.text == text]
        return self.browser.open(_one(links, f'link {text!r}', sorted({l.text for l in self.links})).href)


class _PageParser(HTMLParser):
    def __init__(self, page):
        super().__init__(convert_charrefs=True)
        self.page = page
        self.form = None
        self.label = None     # [fields inside the label, text chunks]
        self.link = None
        self.select = None
        self.option = None    # [value, text chunks, selected]
        self.textarea = None  # [field, text chunks]
        self.invisible = 0    # inside <script> or <style>
        self.in_title = False

    def add(self, field):
        if self.form is not None:
            self.form.fields.append(field)
        if self.label is not None:
            self.label[0].append(field)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        flags = dict(disabled='disabled' in attrs, required='required' in attrs)
        if tag in ('script', 'style'):
            self.invisible += 1
        elif tag == 'title':
            self.in_title = True
        elif tag == 'form':
            self.form = Form(self.page, attrs.get('action') or '')
            self.page.forms.append(self.form)
        elif tag == 'label':
            self.label = [[], []]
        elif tag == 'a':
            self.link = Link(attrs.get('href'))
        elif tag == 'input':
            self.add(Field((attrs.get('type') or 'text').lower(), attrs.get('name'), attrs.get('value'),
                           checked='checked' in attrs, **flags))
        elif tag == 'button':
            if self.form is not None and (attrs.get('type') or 'submit').lower() == 'submit' and flags['disabled']:
                self.form.submit_disabled = True
        elif tag == 'select':
            self.select = Field('select', attrs.get('name'), **flags)
            self.add(self.select)
        elif tag == 'option' and self.select is not None:
            self.end_option()
            self.option = [attrs.get('value'), [], 'selected' in attrs]
        elif tag == 'textarea':
            self.textarea = [Field('textarea', attrs.get('name'), '', **flags), []]
            self.add(self.textarea[0])
        elif tag == 'br':
            self.handle_data(' ')

    def end_option(self):
        if self.option is not None:
            value, chunks, selected = self.option
            text = _squash(''.join(chunks))
            self.select.options.append([text if value is None else value, text, selected])
            self.option = None

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.invisible = max(0, self.invisible - 1)
        elif tag == 'title':
            self.in_title = False
        elif tag == 'form':
            self.form = None
        elif tag == 'label' and self.label is not None:
            fields, chunks = self.label
            for field in fields:
                field.label = _squash(' '.join(chunks))
            self.label = None
        elif tag == 'a' and self.link is not None:
            self.link.text = _squash(' '.join(self.link.chunks))
            self.page.links.append(self.link)
            if self.form is not None:
                self.form.links.append(self.link)
            self.link = None
        elif tag == 'option':
            self.end_option()
        elif tag == 'select':
            self.end_option()
            self.select = None
        elif tag == 'textarea' and self.textarea is not None:
            field, chunks = self.textarea
            field.value = ''.join(chunks)
            self.textarea = None

    def handle_data(self, data):
        if self.invisible:
            return
        if self.in_title:
            self.page.title += data
        elif self.option is not None:
            self.option[1].append(data)
        elif self.textarea is not None:
            self.textarea[1].append(data)
        else:
            self.page.chunks.append(data)
            if self.form is not None:
                self.form.chunks.append(data)
            if self.label is not None:
                self.label[1].append(data)
            if self.link is not None:
                self.link.chunks.append(data)


class Browser:
    """One user's session. Each has its own cookies, so several users can be logged in at once."""

    def __init__(self, base_url, after_each_request=None):
        self.base_url = base_url.rstrip('/') + '/'
        self.http = requests.Session()
        self.http.trust_env = False  # ignore proxy env vars
        self.http.headers['Connection'] = 'close'  # keep-alive is slow against CherryPy on Windows
        self.page = None
        self.after_each_request = after_each_request

    def _fetch(self, url, params=None):
        response = self.http.get(urljoin(self.page.url if self.page else self.base_url, url), params=params, timeout=60)
        if self.after_each_request:
            self.after_each_request([urlsplit(hop.url).path for hop in response.history + [response]],
                                    response.status_code)
        if response.status_code >= 400:
            raise ServerError(response.status_code, response.url, response.text)
        return response

    def open(self, url, params=None):
        """GET a URL, relative to the current page."""
        self.page = Page(self, self._fetch(url, params))
        return self.page

    def get(self, path, **params):
        """browser.get('/staffer_meal_list', display_all='True')"""
        return self.open(urljoin(self.base_url, path.lstrip('/')), params)

    def json(self, path, **params):
        """For the JSON endpoints (/checkin_badge, /add_vip)."""
        return self._fetch(urljoin(self.base_url, path.lstrip('/')), params).json()

    def click(self, text):
        return self.page.click(text)

    def login(self, person, page=None):
        """Submit the login form. Pass `page` when already on a login page."""
        form = (page or self.get('/login')).form('first_name')
        form.fill(first_name=person.first_name, last_name=person.last_name, email=person.email,
                  zip_code=person.zip_code)
        return form.submit()

    def close(self):
        self.http.close()

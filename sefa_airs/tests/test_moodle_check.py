import csv
from urllib.parse import parse_qs
import httpx
import pytest
import moodle_check
from lms import MoodleClient, MoodleError

CATEGORIES = [
    {'id': 15, 'name': 'School of Economics, Finance and Accounting', 'parent': 0, 'path': '/15'},
    {'id': 31, 'name': 'Remera Campus', 'parent': 15, 'path': '/15/31'},
    {'id': 43, 'name': 'Undergraduate Programmes', 'parent': 31, 'path': '/15/31/43'},
    {'id': 150, 'name': 'Other School', 'parent': 0, 'path': '/150'},
    {'id': 151, 'name': 'Sub of 15x', 'parent': 150, 'path': '/150/151'},
]
COURSES = {31: [{'id': 204, 'shortname': 'AMA', 'fullname': 'ADVANCED MANAGEMENT ACC', 'visible': 1}],
           43: [{'id': 152, 'shortname': 'TAX', 'fullname': 'ADVANCED TAXATION', 'visible': 0}], 15: []}
ALL = ['core_enrol_get_enrolled_users', 'gradereport_user_get_grade_items', 'core_webservice_get_site_info',
       'core_course_get_categories', 'core_course_get_courses_by_field']


def _client(functions=ALL, enrolled=None, admin=False):
    def respond(request):
        p = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        fn = p['wsfunction']
        if fn == 'core_webservice_get_site_info':
            return httpx.Response(200, json={'sitename': 'learn', 'release': '4.5', 'username': 'svc', 'fullname': 'SEFA service',
                                             'userissiteadmin': admin, 'functions': [{'name': f} for f in functions]})
        if fn == 'core_course_get_categories':
            return httpx.Response(200, json=CATEGORIES)
        if fn == 'core_course_get_courses_by_field':
            assert p['field'] == 'category'
            return httpx.Response(200, json={'courses': COURSES.get(int(p['value']), [])})
        if fn == 'core_enrol_get_enrolled_users':
            return httpx.Response(200, json=enrolled or [])
        raise AssertionError(fn)
    return MoodleClient('https://learn.example.test', 'TOKEN123', transport=httpx.MockTransport(respond))


def test_descendants_use_the_category_path_not_id_prefixes():
    assert sorted(moodle_check.descendants(CATEGORIES, 15)) == [15, 31, 43]


def test_collect_courses_labels_and_orders_rows():
    rows = moodle_check.collect_courses(_client(), 15)
    assert [r['moodle_course_id'] for r in rows] == [204, 152]
    assert rows[0]['category'] == 'School of Economics, Finance and Accounting / Remera Campus'
    assert rows[1]['visible'] == 0
    with pytest.raises(MoodleError, match='category 999'):
        moodle_check.collect_courses(_client(), 999)


def test_run_reports_ready_exports_csv_and_never_prints_token(tmp_path):
    lines, target = [], tmp_path / 'courses.csv'
    code = moodle_check.run(_client(), 15, export=str(target), out=lines.append)
    text = '\n'.join(lines)
    assert code == 0 and 'Ready' in text and 'TOKEN123' not in text and '(hidden)' in text
    saved = list(csv.DictReader(target.open(encoding='utf-8')))
    assert [r['moodle_course_id'] for r in saved] == ['204', '152']


def test_run_flags_missing_required_functions():
    lines = []
    code = moodle_check.run(_client(functions=['core_webservice_get_site_info']), 15, out=lines.append)
    assert code == 1 and any('MISSING' in l and 'gradereport_user_get_grade_items' in l for l in lines)


def test_run_warns_when_token_is_site_admin():
    lines = []
    moodle_check.run(_client(admin=True), 15, out=lines.append)
    assert any('site administrator' in l for l in lines)


def test_course_report_gives_counts_only():
    users = [{'id': 1, 'idnumber': 'S1', 'username': 's1', 'lastcourseaccess': 5, 'fullname': 'Secret Name'},
             {'id': 2, 'idnumber': '', 'username': 'teacher', 'lastcourseaccess': 0, 'fullname': 'Other Name'}]
    lines = []
    moodle_check.run(_client(enrolled=users), 15, course=204, out=lines.append)
    text = '\n'.join(lines)
    assert '2 enrolled users, 1 with an ID number, 1 without, 1 have accessed' in text
    assert 'Secret Name' not in text and 'S1' not in text


def test_main_requires_https_and_settings(monkeypatch, capsys):
    monkeypatch.setattr(moodle_check, 'load_env', lambda: None)
    monkeypatch.delenv('MOODLE_URL', raising=False)
    monkeypatch.delenv('MOODLE_TOKEN', raising=False)
    assert moodle_check.main([]) == 2 and 'not both set' in capsys.readouterr().out
    monkeypatch.setenv('MOODLE_URL', 'http://learn.example.test')
    monkeypatch.setenv('MOODLE_TOKEN', 'TOKEN123')
    assert moodle_check.main([]) == 2 and 'https://' in capsys.readouterr().out

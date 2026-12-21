"""HTTP-level workflow tests: float -> offering -> roster -> attendance -> teaching approval -> analytics."""
import re
import pytest
from fastapi.testclient import TestClient
import app as A

PASSWORD = 'password12345'
CSV = 'text/csv'


def _client():
    return TestClient(A.app, raise_server_exceptions=False)


def _token(c, path='/'):
    return re.search(r'name="csrf_token" value="([^"]+)"', c.get(path).text).group(1)


def _login(username):
    c = _client()
    r = c.post('/login', data={'username': username, 'password': PASSWORD, 'csrf_token': _token(c)}, follow_redirects=False)
    assert r.status_code == 303
    return c, _token(c)


@pytest.fixture(scope='module')
def world():
    s = A.SessionLocal()
    for name, role, programme in [('e2e_admin', 'admin', None), ('e2e_lect', 'lecturer', 'Finance'),
                                  ('e2e_ta', 'ta', 'Finance'), ('e2e_hod', 'hod', 'Finance')]:
        if not s.query(A.User).filter_by(username=name).first():
            s.add(A.User(username=name, password_hash=A.crypt.hash(PASSWORD), role=role, programme=programme))
    s.commit()
    lect = s.query(A.User).filter_by(username='e2e_lect').one().id
    ta = s.query(A.User).filter_by(username='e2e_ta').one().id
    s.close()
    admin, t = _login('e2e_admin')
    module = admin.get('/api/curriculum-catalogue?programme=Finance').json()['modules'][0]
    assert admin.post('/api/float-module', data={'programme': 'Finance', 'module_code': module['module_code'], 'academic_year': '2026/2027',
                      'intake': 'E2E', 'session_type': 'morning', 'module_block': 'M1', 'csrf_token': t}).status_code == 200
    form = {'code': module['module_code'], 'title': module['module_title'], 'programme': 'Finance', 'academic_year': '2026/2027',
            'session_type': 'morning', 'intake': 'E2E', 'module': 'M1', 'start_date': '2026-10-05', 'end_date': '2026-10-30',
            'weeks': '4', 'lecturer_id': str(lect), 'csrf_token': t}
    assert admin.post('/courses', data=form, follow_redirects=False).status_code == 303
    s = A.SessionLocal()
    cid = s.query(A.Course).filter(A.Course.code.like(f"{module['module_code']}-E2E-%")).one().id
    s.close()
    assert admin.post('/ta-assignments', data={'ta_id': ta, 'course_id': cid, 'csrf_token': t}, follow_redirects=False).status_code == 303
    return {'admin': (admin, t), 'cid': cid, 'form': form}


def test_duplicate_offering_is_conflict_not_crash(world):
    admin, _ = world['admin']
    assert admin.post('/courses', data=world['form'], follow_redirects=False).status_code == 409


def test_unassigned_lecturer_is_accepted(world):
    admin, t = world['admin']
    form = dict(world['form'], module='M2', lecturer_id='', csrf_token=t)
    admin.post('/api/float-module', data={'programme': 'Finance', 'module_code': form['code'], 'academic_year': '2026/2027',
               'intake': 'E2E', 'session_type': 'morning', 'module_block': 'M2', 'csrf_token': t})
    assert admin.post('/courses', data=form, follow_redirects=False).status_code == 303


def test_full_course_workflow(world):
    cid = world['cid']
    admin, t = world['admin']
    r = admin.post(f'/api/courses/{cid}/credits', data={'credits': '10', 'csrf_token': t}, headers={'accept': 'text/html'}, follow_redirects=False)
    assert r.status_code == 303
    ta, tt = _login('e2e_ta')
    roster = b'Student_No ,name,programme\nE1,One,Finance\nE2,Two,Finance\n'
    r = ta.post(f'/courses/{cid}/imports/preview', data={'kind': 'profiles', 'csrf_token': tt}, files={'file': ('r.csv', roster, CSV)})
    token = re.search(r'/imports/([^/]+)/confirm', r.text).group(1)
    assert ta.post(f'/courses/{cid}/imports/{token}/confirm', data={'csrf_token': tt}, follow_redirects=False).status_code == 303
    att = b'student_no,session_date,status\nE1,2026-10-05,present\nE2,2026-10-05,absent\n'
    r = ta.post(f'/courses/{cid}/imports/preview', data={'kind': 'attendance', 'csrf_token': tt}, files={'file': ('a.csv', att, CSV)})
    token = re.search(r'/imports/([^/]+)/confirm', r.text).group(1)
    assert ta.post(f'/courses/{cid}/imports/{token}/confirm', data={'csrf_token': tt}, follow_redirects=False).status_code == 303

    lect, lt = _login('e2e_lect')
    r = lect.post(f'/courses/{cid}/teaching-plan/import', data={'csrf_token': lt}, files={'file': ('p.csv', b'week_no,planned_topic,planned_hours\n1,Intro,3\n', CSV)})
    assert r.status_code == 200
    item = lect.get(f'/api/courses/{cid}/teaching-plan').json()['topics'][0]['id']
    assert lect.post(f'/api/teaching-plan/{item}/report', data={'delivered_hours': '3', 'csrf_token': lt}).status_code == 200
    assert ta.post(f'/api/teaching-plan/{item}/ta-review', data={'decision': 'verify', 'csrf_token': tt}).status_code == 200
    hod, ht = _login('e2e_hod')
    assert hod.post(f'/api/teaching-plan/{item}/hod-review', data={'decision': 'approve', 'csrf_token': ht}).json()['status'] == 'approved'

    for path in [f'/courses/{cid}', '/', '/monitor', '/monitor.csv', '/ai-risk', f'/api/courses/{cid}/ai-risk',
                 f'/api/courses/{cid}/ai-risk.csv', f'/api/courses/{cid}/weekly-trends', f'/api/courses/{cid}/academic-monitor?as_of=',
                 '/api/academic-monitor', '/api/dashboard', f'/api/courses/{cid}/ai-brief']:
        assert lect.get(path).status_code == 200, path


@pytest.mark.parametrize('body', [b'', b'foo,bar\n1,2\n'])
def test_malformed_attendance_preview_is_rejected_cleanly(world, body):
    ta, tt = _login('e2e_ta')
    r = ta.post(f"/courses/{world['cid']}/imports/preview", data={'kind': 'attendance', 'csrf_token': tt}, files={'file': ('a.csv', body, CSV)})
    assert r.status_code == 200 and 'Import blocked' in r.text


def test_browser_errors_are_friendly():
    c = _client()
    assert c.get('/monitor', headers={'accept': 'text/html'}, follow_redirects=False).headers['location'] == '/'
    assert c.get('/monitor').status_code == 401
    r = c.post('/login', data={'username': 'x', 'password': 'y', 'csrf_token': 'stale'})
    assert r.status_code == 403 and 'expired' in r.text


def test_lms_engagement_and_grades_import(world):
    cid = world['cid']
    lect, lt = _login('e2e_lect')
    sheet = b'student_no,last_access,activities_completed,activities_total\nE1,2026-01-01,2,10\nE2,Never,0,10\nTEACHER,2026-10-01,,\n'
    r = lect.post(f'/courses/{cid}/lms/engagement', data={'csrf_token': lt}, files={'file': ('e.csv', sheet, CSV)}, follow_redirects=False)
    assert r.status_code == 303 and 'msg=' in r.headers['location']
    page = lect.get(r.headers['location']).text
    assert 'LMS engagement saved for 2 students' in page and 'not on this roster' in page
    export = b'First name,ID number,Quiz: Week 1 (Percentage),Course total (Percentage)\nOne,E1,40.00 %,40.00 %\n'
    r = lect.post(f'/courses/{cid}/lms/grades', data={'csrf_token': lt}, files={'file': ('g.csv', export, CSV)}, follow_redirects=False)
    assert r.status_code == 303
    risk = {x['student_no']: x for x in lect.get(f'/api/courses/{cid}/ai-risk').json()['students']}
    assert risk['E2']['lms_last_access'] is None and any('No recorded LMS course access' in x for x in risk['E2']['reasons'])
    assert risk['E1']['lms_completion_percent'] == 20.0
    bad = lect.post(f'/courses/{cid}/lms/engagement', data={'csrf_token': lt}, files={'file': ('e.csv', b'student_no,last_access\nE1,yesterday\n', CSV)})
    assert bad.status_code == 422


def test_ta_cannot_import_lms_grades(world):
    ta, tt = _login('e2e_ta')
    r = ta.post(f"/courses/{world['cid']}/lms/grades", data={'csrf_token': tt}, files={'file': ('g.csv', b'student_no,item,score,max_score\nE1,Quiz,1,2\n', CSV)})
    assert r.status_code == 403


def test_moodle_sync_requires_configuration(world):
    lect, lt = _login('e2e_lect')
    cid = world['cid']
    assert lect.post(f'/courses/{cid}/lms/sync', data={'csrf_token': lt}).status_code == 409
    assert lect.post(f'/courses/{cid}/lms/link', data={'lms_course_id': '42', 'csrf_token': lt}, follow_redirects=False).status_code == 303
    r = lect.post(f'/courses/{cid}/lms/sync', data={'csrf_token': lt})
    assert r.status_code == 502 and 'MOODLE_URL' in r.json()['detail']


def test_feedback_usage_and_pilot_dashboard(world):
    lect, lt = _login('e2e_lect')
    lect.get('/monitor', headers={'accept': 'text/html'})
    assert lect.post('/feedback', data={'feature': 'Risk analytics', 'kind': 'feature_request', 'usefulness': '4', 'ease': '3',
                     'comment': 'Need SMS alerts', 'csrf_token': lt}, follow_redirects=False).status_code == 303
    assert lect.post('/feedback', data={'feature': 'Risk analytics', 'kind': 'bug', 'comment': '', 'csrf_token': lt}).status_code == 400
    assert lect.get('/pilot').status_code == 403
    hod, _ = _login('e2e_hod')
    page = hod.get('/pilot')
    assert page.status_code == 200 and 'Need SMS alerts' in page.text and 'overall readiness' in page.text
    data = hod.get('/api/pilot').json()
    features = {f['feature'] for f in data['by_feature']}
    assert {'Sign-in', 'Academic monitoring'} <= features
    assert 0 < data['benchmark']['readiness_percent'] < 100
    usage = hod.get('/pilot/usage.csv').text
    assert usage.startswith('timestamp_utc,user_pseudonym') and 'e2e_' not in usage
    for name in ('feedback', 'benchmark', 'completeness'):
        assert hod.get(f'/pilot/{name}.csv').status_code == 200
    assert hod.get('/pilot/unknown.csv').status_code == 404


# --- bulk Moodle linking ---
def _code(world):
    s = A.SessionLocal()
    try:
        return s.get(A.Course, world['cid']).code
    finally:
        s.close()


def _upload(client, token, body):
    return client.post('/lms/links/import', data={'csrf_token': token}, files={'file': ('links.csv', body.encode(), CSV)}, follow_redirects=False)


def test_bulk_link_saves_updates_and_reports(world):
    admin, t = world['admin']
    code, cid = _code(world), world['cid']
    r = _upload(admin, t, f'course_code,academic_year,moodle_course_id\n{code},2026/2027,https://learn.uok.ac.rw/course/view.php?id=204\n')
    assert r.status_code == 303 and 'Moodle%20links%20saved' in r.headers['location']  # new or changed, depending on earlier tests
    s = A.SessionLocal(); assert s.get(A.LmsCourseLink, cid).lms_course_id == 204; s.close()
    again = _upload(admin, t, f'course_code,moodle_course_id\n{code},204\n')
    assert '1%20already%20correct' in again.headers['location']
    changed = _upload(admin, t, f'course_code,moodle_course_id\n{code},205\n')
    assert '1%20changed' in changed.headers['location']
    page = admin.get('/lms/links')
    assert page.status_code == 200 and code in page.text and '205' in page.text
    assert f'{code},2026/2027,205' in admin.get('/api/lms/links.csv').text


def test_bulk_link_is_all_or_nothing_and_explains_errors(world):
    admin, t = world['admin']
    code, cid = _code(world), world['cid']
    assert _upload(admin, t, f'course_code,moodle_course_id\n{code},205\n').status_code == 303  # known starting point
    r = _upload(admin, t, f'course_code,moodle_course_id\n{code},300\nNOPE999,301\n')
    assert r.status_code == 422 and 'NOPE999' in r.text
    s = A.SessionLocal(); assert s.get(A.LmsCourseLink, cid).lms_course_id == 205; s.close()  # first row not applied
    wrong_year = _upload(admin, t, f'course_code,academic_year,moodle_course_id\n{code},1999/2000,300\n')
    assert wrong_year.status_code == 422


def test_bulk_link_permissions(world):
    code = _code(world)
    ta, tt = _login('e2e_ta')
    assert ta.get('/lms/links').status_code == 403
    assert _upload(ta, tt, f'course_code,moodle_course_id\n{code},1\n').status_code == 403
    lect, lt = _login('e2e_lect')
    assert lect.get('/lms/links').status_code == 403
    hod, ht = _login('e2e_hod')  # Finance HOD, offering is Finance
    assert hod.get('/lms/links').status_code == 200
    assert _upload(hod, ht, f'course_code,moodle_course_id\n{code},206\n').status_code == 303
    s = A.SessionLocal()
    try:  # a HOD of another programme cannot touch it
        if not s.query(A.User).filter_by(username='e2e_hod_econ').first():
            s.add(A.User(username='e2e_hod_econ', password_hash=A.crypt.hash('password12345'), role='hod', programme='Economics')); s.commit()
    finally:
        s.close()
    other, ot = _login('e2e_hod_econ')
    r = _upload(other, ot, f'course_code,moodle_course_id\n{code},999\n')
    assert r.status_code == 422 and 'cannot change links' in r.text
    assert code not in other.get('/lms/links').text


def test_bulk_link_requires_csrf(world):
    admin, _ = world['admin']
    r = admin.post('/lms/links/import', data={'csrf_token': 'bad'}, files={'file': ('l.csv', b'course_code,moodle_course_id\nA,1\n', CSV)})
    assert r.status_code == 403


# --- Moodle gradebook exports with other separators ---
@pytest.mark.parametrize('sep,name', [(';', 'g.csv'), ('\t', 'g.txt'), (',', 'g.csv')])
def test_moodle_grade_export_accepts_comma_semicolon_and_tab(world, sep, name):
    lect, lt = _login('e2e_lect')
    cid = world['cid']
    header = sep.join(['First name', 'Last name', 'ID number', 'Quiz: Sep Test (Percentage)', 'Assignment: "Case, part 1" (Percentage)'])
    body = (header + '\n' + sep.join(['Ann', 'B', 'E1', '75.5', '-']) + '\n').encode('utf-8-sig')
    r = lect.post(f'/courses/{cid}/lms/grades', data={'csrf_token': lt}, files={'file': (name, body, 'text/plain')}, follow_redirects=False)
    assert r.status_code == 303 and 'grades%20saved' in r.headers['location'].replace('+', '%20')

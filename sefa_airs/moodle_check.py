"""Check the Moodle connection for SEFA-AIRS and list Moodle course IDs.

Run from this folder after putting MOODLE_URL and MOODLE_TOKEN in settings.env:

    python moodle_check.py                       # token, permissions, SEFA courses
    python moodle_check.py --category 15         # another Moodle category id (default 15 = SEFA)
    python moodle_check.py --export sefa_moodle_courses.csv
    python moodle_check.py --course 204          # how many enrolled users carry an ID number

Read-only: it never writes to Moodle or to the SEFA-AIRS database, never prints the token and
never prints student names or numbers (only counts).
"""
import argparse
import csv
import os
import sys
from pathlib import Path

from lms import MoodleClient, MoodleError

ROOT = Path(__file__).resolve().parent
REQUIRED = ('core_enrol_get_enrolled_users', 'gradereport_user_get_grade_items')
HELPFUL = ('core_webservice_get_site_info', 'core_course_get_categories', 'core_course_get_courses_by_field')
SEFA_CATEGORY = 15


def load_env(path=ROOT / 'settings.env'):
    """Same KEY=VALUE format as the app; real environment variables win."""
    try:
        lines = path.read_text(encoding='utf-8-sig').splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if line and not line.startswith('#') and '=' in line:
            key, value = line.split('=', 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def descendants(categories, root_id):
    """Category ids at or below root_id, using Moodle's '/1/15/31' path field."""
    marker = f'/{root_id}/'
    found = {}
    for category in categories:
        path = str(category.get('path') or '') + '/'
        if category['id'] == root_id or marker in path:
            found[category['id']] = category
    return found


def category_label(category, by_id):
    parts, node, guard = [], category, 0
    while node and guard < 10:
        parts.append(node.get('name', ''))
        node = by_id.get(node.get('parent'))
        guard += 1
    return ' / '.join(reversed(parts))


def collect_courses(client, root_id):
    """Return (courses, error) for every course in the category tree under root_id."""
    categories = client.categories()
    tree = descendants(categories, root_id)
    if root_id not in tree:
        raise MoodleError(f'Moodle category {root_id} was not found or the token cannot see it')
    by_id = {c['id']: c for c in categories}
    rows = []
    for category_id, category in sorted(tree.items()):
        for course in client.courses_in_category(category_id):
            rows.append({'moodle_course_id': course['id'], 'shortname': course.get('shortname', ''),
                         'fullname': course.get('fullname', ''), 'idnumber': course.get('idnumber', ''),
                         'category': category_label(category, by_id), 'visible': int(bool(course.get('visible', 1)))})
    rows.sort(key=lambda r: (r['category'], r['fullname'].lower(), r['moodle_course_id']))
    return rows


def enrolment_report(client, course_id):
    users = client.call('core_enrol_get_enrolled_users', courseid=course_id)
    with_number = sum(1 for u in users if str(u.get('idnumber') or '').strip())
    ever = sum(1 for u in users if u.get('lastcourseaccess'))
    return {'enrolled': len(users), 'with_id_number': with_number, 'without_id_number': len(users) - with_number,
            'ever_accessed': ever}


def run(client, category, export=None, course=None, out=print):
    """Return a process exit code (0 = ready to sync)."""
    problems = 0
    info = client.site_info()
    allowed = {f.get('name') for f in info.get('functions', [])}
    out(f"Connected to: {info.get('sitename', '?')} (Moodle {info.get('release', '?')})")
    out(f"Token belongs to: {info.get('fullname') or info.get('username')} [{info.get('username')}]")
    for name in REQUIRED:
        ok = name in allowed
        problems += not ok
        out(f"  {'OK     ' if ok else 'MISSING'} {name}" + ('' if ok else '  <- add to the external service (required for Sync now)'))
    for name in HELPFUL:
        out(f"  {'OK     ' if name in allowed else 'missing'} {name}" + ('' if name in allowed else '  (only needed for course listing)'))
    if info.get('userissiteadmin'):
        out('  WARNING: the token belongs to a site administrator. Use a dedicated service account with only the access it needs.')
    if course:
        report = enrolment_report(client, course)
        out(f"\nMoodle course {course}: {report['enrolled']} enrolled users, {report['with_id_number']} with an ID number, "
            f"{report['without_id_number']} without, {report['ever_accessed']} have accessed the course.")
        if report['without_id_number']:
            out('  Users without an ID number are matched by Moodle username instead; teachers and others are skipped by the sync.')
    if 'core_course_get_categories' in allowed and 'core_course_get_courses_by_field' in allowed:
        rows = collect_courses(client, category)
        out(f'\nCourses in Moodle category {category} and below: {len(rows)}')
        for row in rows:
            out(f"  id={row['moodle_course_id']:<5} {row['fullname']}  [{row['category']}]" + ('' if row['visible'] else '  (hidden)'))
        if export:
            with open(export, 'w', newline='', encoding='utf-8') as handle:
                writer = csv.DictWriter(handle, fieldnames=list(rows[0]) if rows else ['moodle_course_id'])
                writer.writeheader()
                writer.writerows(rows)
            out(f'\nWrote {len(rows)} courses to {export}')
    out('\nReady: open a course in SEFA-AIRS, save its Moodle course ID, then press "Sync now".' if not problems
        else f'\n{problems} required function(s) missing: ask the Moodle administrator to add them to the service.')
    return 1 if problems else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--category', type=int, default=SEFA_CATEGORY)
    parser.add_argument('--export')
    parser.add_argument('--course', type=int)
    args = parser.parse_args(argv)
    load_env()
    url, token = os.getenv('MOODLE_URL'), os.getenv('MOODLE_TOKEN')
    if not url or not token:
        print('MOODLE_URL and MOODLE_TOKEN are not both set. Copy settings.env.example to settings.env and fill them in.')
        return 2
    if not url.lower().startswith('https://'):
        print('MOODLE_URL should start with https:// so the token is not sent in clear text.')
        return 2
    try:
        return run(MoodleClient(url, token), args.category, args.export, args.course)
    except MoodleError as exc:
        print(f'FAILED: {exc}')
        return 1


if __name__ == '__main__':
    sys.exit(main())

import pytest
from lms import parse_link_rows, moodle_course_id


def test_moodle_course_id_accepts_numbers_and_addresses():
    assert moodle_course_id('204') == 204 and moodle_course_id(204.0) == 204 and moodle_course_id(' 12 ') == 12
    assert moodle_course_id('https://learn.uok.ac.rw/course/view.php?id=237') == 237
    for bad in ('', '0', '-3', 'abc', 'https://learn.uok.ac.rw/course/'):
        with pytest.raises(ValueError):
            moodle_course_id(bad)


def test_parse_link_rows_checks_columns_duplicates_and_ids():
    records, errors = parse_link_rows([{'course_code': 'A1', 'moodle_course_id': '5', 'academic_year': '2026/2027'},
                                       {'course_code': 'A1', 'moodle_course_id': '6', 'academic_year': '2026/2027'},
                                       {'course_code': 'A2', 'moodle_course_id': 'x'}, {'course_code': '', 'moodle_course_id': '1'}])
    assert len(records) == 1 and records[0]['moodle_course_id'] == 5
    assert errors == ['Row 3: A1 appears more than once', 'Row 4: moodle_course_id must be a positive number or a Moodle course address containing id=',
                      'Row 5: missing course_code']
    assert parse_link_rows([{'code': 'A1', 'moodle_course_id': '5'}])[0][0]['course_code'] == 'A1'
    with pytest.raises(ValueError, match='Required columns'):
        parse_link_rows([{'course_code': 'A1'}])

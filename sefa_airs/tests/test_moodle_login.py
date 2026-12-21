import httpx
import pytest
import moodle_login
from lms import MoodleError


def _transport(payload, seen=None):
    def respond(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(200, json=payload)
    return httpx.MockTransport(respond)


def test_request_token_success_posts_credentials_in_body_not_url():
    seen = []
    token = moodle_login.request_token('https://learn.example.test/', 'dean', 'S3cret!', transport=_transport({'token': 'abc123'}, seen))
    assert token == 'abc123'
    request = seen[0]
    assert str(request.url) == 'https://learn.example.test/login/token.php'
    assert b'S3cret' in request.content and 'S3cret' not in str(request.url)
    assert b'service=moodle_mobile_app' in request.content


@pytest.mark.parametrize('code,text', [('invalidlogin', 'username or password'), ('servicenotavailable', 'administrator'),
                                       ('enablewsdisabled', 'switched off'), ('weird', 'weird')])
def test_request_token_explains_refusals(code, text):
    with pytest.raises(MoodleError, match=text):
        moodle_login.request_token('https://learn.example.test', 'dean', 'x', transport=_transport({'error': 'x', 'errorcode': code}))


def test_request_token_requires_https_and_hides_request_details():
    with pytest.raises(MoodleError, match='https://'):
        moodle_login.request_token('http://learn.example.test', 'dean', 'x')
    def boom(request):
        raise httpx.ConnectError('failed for S3cret')
    with pytest.raises(MoodleError) as info:
        moodle_login.request_token('https://learn.example.test', 'dean', 'S3cret', transport=httpx.MockTransport(boom))
    assert 'S3cret' not in str(info.value)


def test_save_token_replaces_or_appends_and_locks_permissions(tmp_path):
    path = tmp_path / 'settings.env'
    path.write_text('MOODLE_URL=https://learn.example.test\n# MOODLE_TOKEN=paste-token-here\nCOOKIE_SECURE=0\n')
    moodle_login.save_token('tok1', path)
    assert path.read_text() == 'MOODLE_URL=https://learn.example.test\nMOODLE_TOKEN=tok1\nCOOKIE_SECURE=0\n'
    moodle_login.save_token('tok2', path)
    assert path.read_text().count('MOODLE_TOKEN=') == 1 and 'tok2' in path.read_text()
    assert (path.stat().st_mode & 0o077) == 0
    fresh = tmp_path / 'new.env'
    moodle_login.save_token('tok3', fresh)
    assert 'MOODLE_TOKEN=tok3' in fresh.read_text()


def test_main_never_prints_token_or_password(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(moodle_login.moodle_check, 'load_env', lambda: None)
    monkeypatch.setenv('MOODLE_URL', 'https://learn.example.test')
    monkeypatch.setattr(moodle_login, 'getpass', type('G', (), {'getpass': staticmethod(lambda prompt='': 'S3cret!')}))
    monkeypatch.setattr(moodle_login, 'request_token', lambda *a, **k: 'TOKEN-XYZ')
    monkeypatch.setattr(moodle_login, 'save_token', lambda token, path=None: None)
    monkeypatch.delenv('MOODLE_TOKEN', raising=False)
    assert moodle_login.main(['--username', 'dean', '--no-check']) == 0
    out = capsys.readouterr().out
    assert 'TOKEN-XYZ' not in out and 'S3cret' not in out and 'saved' in out

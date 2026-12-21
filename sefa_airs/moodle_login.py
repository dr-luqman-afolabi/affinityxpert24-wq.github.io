"""Get your own Moodle token without an administrator, the same way the Moodle mobile app does.

Run on your own computer, from this folder:

    python moodle_login.py

You type your normal UoK Moodle username and password at the prompt (the password is not shown, not stored
and never passed on the command line). The script asks Moodle for a token for the "Moodle mobile web
service", saves it as MOODLE_TOKEN in settings.env (owner-only permissions) and then runs the same
read-only check as moodle_check.py. The token is never printed.

What to know first:
* The token acts as YOU. SEFA-AIRS can only read what your own Moodle account can read.
* It works only if UoK has left the mobile web service switched on and uses password sign-in. If Moodle
  refuses, this script stops; it does not try to get around that. Single sign-on or two-step verification
  accounts usually cannot use it.
* Use only for your own account, and follow UoK's acceptable-use rules.
* To revoke: Moodle -> Preferences -> Security keys, or change your Moodle password.
"""
import argparse
import getpass
import os
import re
import sys
from pathlib import Path

from lms import MoodleClient, MoodleError
import moodle_check

ROOT = Path(__file__).resolve().parent
DEFAULT_SERVICE = 'moodle_mobile_app'
FRIENDLY = {
    'invalidlogin': 'Moodle did not accept that username or password.',
    'servicenotavailable': 'The mobile web service is not available for this account on this site. Only a Moodle administrator can enable it.',
    'enablewsdisabled': 'Web services are switched off on this Moodle site.',
    'usernamerequired': 'A username is required.',
    'sitemaintenance': 'The Moodle site is in maintenance mode. Try again later.',
    'requirecorrectaccess': 'Moodle refused this sign-in method (the site may use single sign-on or two-step verification).',
}


def request_token(base_url, username, password, service=DEFAULT_SERVICE, transport=None, timeout=30):
    """Ask Moodle for a token for this user. Returns the token string or raises MoodleError."""
    import httpx
    if not base_url.lower().startswith('https://'):
        raise MoodleError('MOODLE_URL must start with https:// so your password is not sent in clear text.')
    endpoint = base_url.rstrip('/') + '/login/token.php'
    try:
        with httpx.Client(transport=transport, timeout=timeout) as client:
            response = client.post(endpoint, data={'username': username, 'password': password, 'service': service})
            response.raise_for_status()
            data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise MoodleError(f'Could not reach Moodle: {exc.__class__.__name__}') from None  # never echo request details
    if isinstance(data, dict) and data.get('token'):
        return str(data['token'])
    code = (data or {}).get('errorcode', '') if isinstance(data, dict) else ''
    raise MoodleError(FRIENDLY.get(code) or f"Moodle refused the request ({code or 'no token returned'}).")


def save_token(token, path=ROOT / 'settings.env'):
    """Write MOODLE_TOKEN into settings.env, replacing any existing line, with owner-only permissions."""
    if path.exists():
        lines = path.read_text(encoding='utf-8-sig').splitlines()
    else:
        example = ROOT / 'settings.env.example'
        lines = example.read_text(encoding='utf-8').splitlines() if example.exists() else []
    pattern = re.compile(r'^\s*#?\s*MOODLE_TOKEN\s*=')
    replaced = False
    for i, line in enumerate(lines):
        if pattern.match(line):
            lines[i] = f'MOODLE_TOKEN={token}'
            replaced = True
            break
    if not replaced:
        lines.append(f'MOODLE_TOKEN={token}')
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass  # Windows: the file stays in your own profile folder


def main(argv=None):
    parser = argparse.ArgumentParser(description='Get your own Moodle token and save it to settings.env')
    parser.add_argument('--service', default=DEFAULT_SERVICE)
    parser.add_argument('--username', help='skip the username prompt (the password is always prompted)')
    parser.add_argument('--no-check', action='store_true', help='save the token but do not run the connection check')
    args = parser.parse_args(argv)
    moodle_check.load_env()
    url = os.getenv('MOODLE_URL')
    if not url:
        print('MOODLE_URL is not set. Copy settings.env.example to settings.env first.')
        return 2
    username = args.username or input('Moodle username: ').strip()
    password = getpass.getpass('Moodle password (not shown): ')
    if not username or not password:
        print('A username and password are both required.')
        return 2
    try:
        token = request_token(url, username, password, args.service)
    except MoodleError as exc:
        print(f'FAILED: {exc}')
        return 1
    finally:
        password = None
    save_token(token)
    print('Token saved to settings.env (not shown). It acts as your own Moodle account.')
    if args.no_check:
        return 0
    os.environ['MOODLE_TOKEN'] = token
    try:
        return moodle_check.run(MoodleClient(url, token), moodle_check.SEFA_CATEGORY)
    except MoodleError as exc:
        print(f'Check failed: {exc}')
        return 1


if __name__ == '__main__':
    sys.exit(main())

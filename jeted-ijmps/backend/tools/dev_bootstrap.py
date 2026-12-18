"""DEV ONLY: give the NOLOGIN application role a password so docker-compose can run the API as least-privilege `jeted_app`.

In staging/production the role and its secret are provisioned by operations from the secret manager (backend plan §5.3).
"""

from __future__ import annotations

import os
import sys

import psycopg
from psycopg import sql


def main() -> int:
    if os.environ.get("JETED_ENV", "dev") in {"production", "staging"}:
        print("dev_bootstrap refuses to run outside dev/test", file=sys.stderr)
        return 2
    url, password = os.environ["JETED_BOOTSTRAP_ADMIN_URL"], os.environ["JETED_APP_DB_PASSWORD"]
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL("ALTER ROLE jeted_app LOGIN PASSWORD {}").format(sql.Literal(password)))
    print("jeted_app can now log in (dev only)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

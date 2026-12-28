import os
import time
from pathlib import Path

import jwt

HERE = Path(__file__).resolve().parent
API = Path(os.getenv("BENCH_API", HERE.parents[1] / "api")).resolve()
SERVER = os.getenv("BENCH_SERVER", "postgresql://postgres@127.0.0.1:55461/")
DB = os.getenv("BENCH_DB", "idrak_bench")
PORT = int(os.getenv("BENCH_PORT", "8099"))
BASE = f"http://127.0.0.1:{PORT}"
OUT = Path(os.getenv("BENCH_OUT", HERE / "out"))
SECRET = "local-measurement-only-not-a-real-secret"
USER = "11111111-1111-4111-8111-111111111111"
EMAIL = "bench@test.example.com"

if not SERVER.startswith(("postgresql://postgres@127.0.0.1:", "postgresql://postgres@localhost:")):
    raise SystemExit("These tools only run against a PostgreSQL on this computer.")


def token() -> str:
    now = int(time.time())
    return jwt.encode({"sub": USER, "aud": "authenticated", "email": EMAIL, "iat": now, "exp": now + 86400}, SECRET, algorithm="HS256")


def org_id() -> str:
    return (OUT / f"{DB}.org").read_text().strip()


def headers() -> dict:
    return {"Authorization": f"Bearer {token()}", "X-Org-Id": org_id()}

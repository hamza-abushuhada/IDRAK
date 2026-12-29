"""What the browser keeps for a signed-in owner of the bench shop, for web.mjs. Only the local API accepts it."""
import json
import time

import common as C

who = {"id": C.USER, "aud": "authenticated", "role": "authenticated", "email": C.EMAIL, "app_metadata": {}, "user_metadata": {},
       "created_at": "2026-01-01T00:00:00Z"}
kept = {"access_token": C.token(), "refresh_token": "local", "token_type": "bearer", "expires_in": 86400, "expires_at": int(time.time()) + 86400, "user": who}
(C.OUT / "session.json").write_text(json.dumps({"basira-auth": json.dumps(kept), "basira_org": C.org_id()}))
print("session for", C.DB)

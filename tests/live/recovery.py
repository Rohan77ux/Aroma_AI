"""Exercise expiry and stop only the disposable Compose project's PostgreSQL."""

import subprocess, time, jwt, concurrent.futures
from journey import account, cfg, root
from pathlib import Path

assert root.resolve().parent == Path("/private/tmp") and root.name.startswith(
    "aroma-live-"
)
assert cfg["DATABASE_URL"].endswith("@127.0.0.1:15433/aromatest")
compose = ["docker", "compose", "--project-directory", str(root), "-p", root.name]
a, _, uid = account(None)
b, _, other = account(None)


def profile(i):
    client, expected = (a, uid) if i % 2 else (b, other)
    return (
        client.get("/auth/me").json()["user_id"] == expected
        and client.get("/sessions").json() == []
    )


with concurrent.futures.ThreadPoolExecutor(8) as pool:
    assert all(pool.map(profile, range(16)))
print("PASS concurrent accounts", flush=True)
cookie = next(c for c in a.cookies.jar if c.name == "access_token")
claims = jwt.decode(cookie.value, cfg["JWT_SECRET"], algorithms=["HS256"])
claims["exp"] = int(time.time()) + 2
cookie.value = jwt.encode(claims, cfg["JWT_SECRET"], algorithm="HS256")
assert a.get("/auth/me").status_code == 200
time.sleep(3)
assert a.get("/auth/me").status_code == 401
assert a.post("/auth/refresh").status_code == 200 and profile(1)
print("PASS expired access and refresh", flush=True)
try:
    subprocess.run(compose + ["stop", "postgres"], check=True)
    r = a.get("/sessions", timeout=10)
    print("Outage response", r.status_code, flush=True)
finally:
    subprocess.run(compose + ["start", "postgres"], check=True)
for i in range(30):
    if a.get("/sessions").status_code == 200:
        break
    time.sleep(1)
assert profile(1) and profile(2)
print("PASS database recovery")
assert r.status_code == 503 and r.json() == {
    "detail": "Database unavailable. Please retry."
}
print("PASS safe outage message")

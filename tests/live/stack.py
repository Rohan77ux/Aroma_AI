"""Start just the test processes. Only migrate the test database created by setup.py."""

import os, sys, subprocess, pathlib, time, signal
from dotenv import dotenv_values

root = pathlib.Path(sys.argv[1]).resolve()
assert root.parent == pathlib.Path("/private/tmp") and root.name.startswith(
    "aroma-live-"
)
env = dotenv_values(root / ".env")
assert env["DATABASE_URL"].startswith("postgresql://aromatest:") and env[
    "DATABASE_URL"
].endswith("@127.0.0.1:15433/aromatest")
env = {
    **os.environ,
    **env,
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONUNBUFFERED": "1",
    "NEXT_TELEMETRY_DISABLED": "1",
}
if (root / "cert.pem").exists():
    env["MCP_ALLOWED_URLS"] = "https://127.0.0.1:18443/mcp"
    env["MCP_READ_ONLY_TOOLS"] = '{"https://127.0.0.1:18443/mcp":["lookup"]}'
    env["MCP_CA_FILE"] = str(root / "cert.pem")
children = []


def launch(name, cmd, cwd=None):
    with (root / (name + ".log")).open("w") as log:
        proc = subprocess.Popen(
            cmd, stdout=log, stderr=log, env=env, cwd=cwd, start_new_session=True
        )
        children.append(proc)
        print(name, proc.pid, flush=True)
        return proc


try:
    if (
        launch("migration", [sys.executable, "-m", "alembic", "upgrade", "head"]).wait()
        != 0
    ):
        raise RuntimeError("migration failed")
    if (root / "cert.pem").exists():
        launch("fixture", [sys.executable, "tests/live/fixture.py", str(root)])
    launch(
        "api",
        [
            sys.executable,
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
            "--no-access-log",
        ],
    )
    launch("worker", [sys.executable, "-m", "workers.rag_pdf_worker"])
    launch(
        "frontend",
        [
            "node",
            "node_modules/next/dist/bin/next",
            "start",
            "--hostname",
            "127.0.0.1",
            "--port",
            "3000",
        ],
        "frontend",
    )
    for _ in range(1500):
        if (root / "stop").exists():
            break
        time.sleep(1)
finally:
    for child in reversed(children):
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
    for child in children:
        try:
            child.wait(5)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)

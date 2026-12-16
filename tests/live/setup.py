"""Create a unique, local-only integration stack without using existing data volumes."""

import json, secrets, tempfile, pathlib, yaml
from urllib.parse import quote

root = pathlib.Path(tempfile.mkdtemp(prefix="aroma-live-", dir="/private/tmp"))
compose = yaml.safe_load(pathlib.Path("docker/docker-compose.yml").read_text())
compose["name"] = root.name
password = lambda: secrets.token_hex(24)
env = {
    k: password()
    for k in [
        "MINIO_ACCESS_KEY",
        "MINIO_SECRET_KEY",
        "JWT_SECRET",
        "REDIS_PASSWORD",
        "QDRANT_API_KEY",
        "POSTGRES_PASSWORD",
        "RABBITMQ_DEFAULT_PASS",
    ]
}
env.update(
    POSTGRES_USER="aromatest",
    POSTGRES_DB="aromatest",
    RABBITMQ_DEFAULT_USER="aromatest",
    MINIO_ENDPOINT="127.0.0.1:19000",
    MINIO_BUCKET="aroma-verify",
    MINIO_SECURE="false",
    FRONTEND_ORIGIN="http://localhost:3000",
    AROMA_ENV="test",
    COOKIE_SECURE="false",
    MCP_ALLOWED_URLS="",
    MCP_READ_ONLY_TOOLS="{}",
    QDRANT_URL="http://127.0.0.1:16333",
    DATABASE_URL=f"postgresql://aromatest:{env['POSTGRES_PASSWORD']}@127.0.0.1:15433/aromatest",
    REDIS_URL=f"redis://:{env['REDIS_PASSWORD']}@127.0.0.1:16379",
    RABBITMQ_URL=f"amqp://aromatest:{env['RABBITMQ_DEFAULT_PASS']}@127.0.0.1:15672/",
)
for name, service in compose["services"].items():
    service.pop("container_name", None)
    service.pop("restart", None)
    port = service["ports"][0].split(":")
    service["ports"] = [f"127.0.0.1:{10000 + int(port[1])}:{port[2]}"]
    if name == "qdrant":
        service["volumes"] = ["vectors:/qdrant/storage"]
compose["volumes"]["vectors"] = None
(root / "compose.yaml").write_text(yaml.safe_dump(compose))
(root / ".env").write_text("".join(f"{k}={v}\n" for k, v in env.items()))
(root / ".env").chmod(0o600)
print(root)

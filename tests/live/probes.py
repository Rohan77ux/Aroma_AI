"""Opt-in probes for the configured providers. Output excludes credentials and raw errors."""

import sys, concurrent.futures
import psycopg2, httpx
from dotenv import dotenv_values

cfg = dotenv_values(".env")


def postgres():
    with psycopg2.connect(
        cfg["DATABASE_URL"],
        sslmode="require",
        connect_timeout=10,
        options="-c default_transaction_read_only=on",
    ) as db:
        with db.cursor() as cur:
            cur.execute("BEGIN READ ONLY")
            cur.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema='public'"
            )
            tables = {row[0] for row in cur.fetchall()}
            print(
                "Neon connected. Missing tables:",
                sorted(
                    {
                        "documents",
                        "users",
                        "messages",
                        "sessions",
                        "mcp_servers",
                        "alembic_version",
                    }
                    - tables
                ),
            )
            if "alembic_version" in tables:
                cur.execute("SELECT version_num FROM alembic_version")
                print(
                    "Neon revisions",
                    [
                        r[0]
                        if r[0]
                        in (
                            "65f4f736e748",
                            "a1b2c3d4e5f6",
                            "860a60d45746",
                            "91a23bf721cb",
                        )
                        else "unknown"
                        for r in cur.fetchall()
                    ],
                )
            db.rollback()


def probe(name):
    try:
        if name == "Neon":
            return postgres()
        api = cfg[name + "_API_KEY"]
        headers = {"Authorization": "Bearer " + api}
        with httpx.Client(timeout=18) as c:
            if name == "OPENAI":
                res = c.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers=headers,
                    json={
                        "model": "gpt-4.1-mini",
                        "messages": [
                            {"role": "user", "content": "Reply only with BLUE."}
                        ],
                        "max_completion_tokens": 8,
                    },
                )
                print(
                    name,
                    "chat",
                    res.status_code,
                    res.is_success
                    and "BLUE" in res.json()["choices"][0]["message"]["content"],
                )
                res = c.post(
                    "https://api.openai.com/v1/embeddings",
                    headers=headers,
                    json={
                        "input": "Aroma synthetic document",
                        "model": "text-embedding-3-small",
                    },
                )
                print(
                    name,
                    "embedding",
                    res.status_code,
                    res.is_success and len(res.json()["data"][0]["embedding"]),
                )
            elif name == "TAVILY":
                res = c.post(
                    "https://api.tavily.com/search",
                    headers=headers,
                    json={
                        "query": "Python official programming language documentation",
                        "max_results": 2,
                    },
                )
                print(
                    name,
                    "search",
                    res.status_code,
                    res.is_success
                    and any("python.org" in r["url"] for r in res.json()["results"]),
                )
            else:
                headers = {"Authorization": "Token " + api}
                res = c.post(
                    "https://api.deepgram.com/v1/speak?model=aura-asteria-en&encoding=linear16&sample_rate=16000",
                    headers=headers,
                    json={"text": "What is the capital city of France?"},
                )
                print(
                    name,
                    "speech",
                    res.status_code,
                    len(res.content) if res.is_success else 0,
                )
                if res.is_success:
                    from pathlib import Path

                    Path(sys.argv[1], "question.wav").write_bytes(res.content)
                    res = c.post(
                        "https://api.deepgram.com/v1/listen?model=nova-2",
                        headers={**headers, "Content-Type": "audio/wav"},
                        content=res.content,
                    )
                    print(
                        name,
                        "transcription",
                        res.status_code,
                        res.is_success
                        and "france"
                        in res.json()["results"]["channels"][0]["alternatives"][0][
                            "transcript"
                        ].lower(),
                    )
            if not res.is_success:
                try:
                    code = res.json().get("error", {}).get("code")
                    if code in (
                        "insufficient_quota",
                        "invalid_api_key",
                        "rate_limit_exceeded",
                    ):
                        print(name, code)
                except Exception:
                    pass
    except Exception as e:
        print(name, type(e).__name__, getattr(e, "pgcode", None))
        if name == "Neon" and "unsupported startup parameter" in str(e):
            print("Unsupported startup parameter")


with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    list(
        pool.map(
            probe,
            ["Neon"]
            if "--database-only" in sys.argv
            else ["Neon", "OPENAI", "TAVILY", "DEEPGRAM"],
        )
    )

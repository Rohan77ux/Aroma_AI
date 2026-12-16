"""Live API checks. Use only with the isolated stack started by stack.py."""

import httpx, concurrent.futures, time, uuid, json, secrets, sys
from pathlib import Path
import pymupdf
from dotenv import dotenv_values
from minio import Minio
from qdrant_client import QdrantClient, models

failures = []
root = Path(sys.argv[1])
cfg = dotenv_values(root / ".env")
assert (
    cfg["MINIO_ENDPOINT"] == "127.0.0.1:19000"
    and cfg["QDRANT_URL"] == "http://127.0.0.1:16333"
)


def check(name, value, *meta):
    if not value:
        failures.append(name)
    print("PASS" if value else "FAIL", name, *meta, flush=True)


def new():
    return uuid.uuid4().hex


def account(_):
    c = httpx.Client(base_url="http://127.0.0.1:8000", timeout=100)
    data = dict(
        email=new() + "@example.org", password=secrets.token_hex(14), remember_me=True
    )
    r = c.post("/auth/signup", json=data)
    check("signup", r.status_code == 200, r.status_code)
    return c, data, r.json()["user_id"]


def ask(c, sid, prompt, fid=None):
    r = c.post("/chat/stream", json=dict(message=prompt, session_id=sid, file_id=fid))
    if r.status_code != 200:
        print("HTTP chat", r.status_code)
        return ""
    events = [json.loads(l) for l in r.text.splitlines()]
    print(
        "EVENTS",
        [e["text"] for e in events if e["type"] == "status"],
        events[-1]["type"],
        flush=True,
    )
    return "".join(e["text"] for e in events if e["type"] == "text")


def run():
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        (a, login, uid), (b, _, _) = pool.map(account, range(2))
        for c in [a, b]:
            check("account cookie", c.get("/auth/me").status_code == 200)
        sid = new()
        pdf = pymupdf.open()
        pdf.new_page().insert_text(
            (55, 52),
            "Fictional Cedar course handbook. The capstone deadline is 19 April 2031.",
        )
        pdf.new_page().insert_text(
            (55, 52),
            "Cedar capstone extensions require written approval by the Amber Panel.",
        )
        payload = pdf.tobytes()
        pdf.close()

        def upload(name, data):
            return a.post(
                "/upload", files={"files": (name, data)}, data={"session_id": sid}
            ).json()["files"][0]

        doc = upload("course.pdf", payload)
        print("uploaded", doc.get("status"), flush=True)
        other = new()
        first = pool.submit(
            ask,
            b,
            other,
            "Please remember my favorite color is lavender. Respond only with the name of my favorite color.",
        )
        web = pool.submit(
            ask,
            a,
            new(),
            "Search the web for Python programming language official documentation and name the official domain.",
        )
        check("unsupported image", upload("bad.png", b"image")["status"] == "FAILED")
        bad = upload("damaged.pdf", b"%PDF-1.7\nincomplete")
        if "file_id" in doc:
            fid = doc["file_id"]
            check("duplicate", upload("same.pdf", payload).get("file_id") == fid)
            check(
                "foreign document denied",
                b.get("/upload/status/" + fid).status_code == 403,
            )
            check("foreign chat denied", b.get("/messages/" + sid).status_code == 403)
            check(
                "foreign upload denied",
                b.post(
                    "/upload",
                    data={"session_id": sid},
                    files={"files": ("x.txt", b"test")},
                ).status_code
                == 403,
            )
            start = time.monotonic()
            while time.monotonic() - start < 155:
                row = a.get("/upload/status/" + fid).json()
                if row["status"] in ("COMPLETED", "FAILED"):
                    break
                time.sleep(2)
            check(
                "PDF indexing",
                row["status"] == "COMPLETED",
                row["status"],
                row.get("chunk_count"),
            )
            if row["status"] == "COMPLETED":
                text = ask(
                    a,
                    sid,
                    "Using the attached course handbook, what is the capstone deadline and who approves extensions? Cite the file name and page numbers.",
                    fid,
                )
                print("handbook", text[:400], flush=True)
                check(
                    "PDF answer",
                    "2031" in text and "amber" in text.lower() and "19" in text,
                )
                check(
                    "PDF citation",
                    "course.pdf" in text.lower() and "1" in text and "2" in text,
                )
            bucket = Minio(
                cfg["MINIO_ENDPOINT"],
                access_key=cfg["MINIO_ACCESS_KEY"],
                secret_key=cfg["MINIO_SECRET_KEY"],
                secure=False,
            )
            q = QdrantClient(
                url=cfg["QDRANT_URL"],
                api_key=cfg["QDRANT_API_KEY"],
                check_compatibility=False,
            )

            def count():
                return q.count(
                    "docs",
                    count_filter=models.Filter(
                        must=[
                            models.FieldCondition(
                                key="metadata.file_id",
                                match=models.MatchValue(value=fid),
                            )
                        ]
                    ),
                ).count

            def stored():
                return len(
                    list(bucket.list_objects(cfg["MINIO_BUCKET"], prefix="docs/" + fid))
                )

            check(
                "object and vector verification",
                stored() == 1 and count() == 2,
                stored(),
                count(),
            )
        reply = first.result()
        check("live AI chat", "lavender" in reply.lower(), reply[:120])
        webreply = web.result()
        check("web response", "python.org" in webreply.lower(), webreply[:170])
        mem = b.get("/memory").json()
        check("memory saved", "lavender" in str(mem).lower())
        second = ask(
            b,
            new(),
            "Which color did I previously tell you was my favorite? Give the color alone.",
        )
        check("memory recall", "lavender" in second.lower(), second[:90])
        check(
            "memory deletion",
            b.delete("/memory").status_code == 200
            and b.get("/memory").json()["count"] == 0,
        )
        if bad.get("file_id"):
            for _ in range(70):
                badstatus = a.get("/upload/status/" + bad["file_id"]).json()["status"]
                if badstatus in ("COMPLETED", "FAILED"):
                    break
                time.sleep(2)
            check("corrupt PDF fails", badstatus == "FAILED", badstatus)
        before = a.cookies.get("access_token")
        check(
            "logout",
            a.post("/auth/logout").status_code == 200
            and a.get("/auth/me").status_code == 401,
        )
        check(
            "logged out token denied",
            a.get("/auth/me", headers={"Authorization": "Bearer " + before}).status_code
            == 401,
        )
        check("signin", a.post("/auth/signin", json=login).status_code == 200)
        check("restored history", len(a.get("/messages/" + sid).json()) == 2)
        check("refresh rotation", a.post("/auth/refresh").status_code == 200)
        check(
            "delete account history",
            a.delete("/sessions").status_code == 200 and not a.get("/sessions").json(),
        )
        if doc.get("file_id"):
            check("object and vector removal", stored() == 0 and count() == 0)
        check(
            "second user history remains", len(b.get("/messages/" + other).json()) == 2
        )
        b.post("/auth/logout")


if __name__ == "__main__":
    run()
    assert not failures, failures

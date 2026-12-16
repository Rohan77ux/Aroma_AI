"""Offline regression checks. Run in a dedicated process with unittest discover -s tests."""

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

sandbox = TemporaryDirectory()
os.environ.update(
    DATABASE_URL="sqlite:///" + str(Path(sandbox.name) / "checks.db"),
    JWT_SECRET="temporary-test-key" * 4,
    COOKIE_SECURE="false",
    AROMA_ENV="test",
    OPENAI_API_KEY="dummy",
    DEEPGRAM_API_KEY="dummy",
    MINIO_ACCESS_KEY="dummy",
    MINIO_SECRET_KEY="dummy-key",
    RABBITMQ_URL="amqp://localhost",
    MCP_ALLOWED_URLS="https://example.org/mcp",
    MCP_READ_ONLY_TOOLS="{}",
    QDRANT_API_KEY="",
    QDRANT_URL="http://127.0.0.1:6333",
    REDIS_URL="redis://localhost:1",
    FRONTEND_ORIGIN="http://localhost:3000",
)
from fastapi.testclient import TestClient
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
import main
import security
import redis_client
from db import Base, engine, SessionLocal
from crud.session import create_session
from models.message import Message
from models.document import Document
from workers import rag_pdf_worker
from ingestion import validate, dispatch


class Checks(unittest.TestCase):
    def setUp(self):
        self.assertEqual(engine.url.database, str(Path(sandbox.name) / "checks.db"))
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        self.client = TestClient(main.app)
        self.cache = MagicMock()
        self.cache.pipeline.return_value.incr.return_value.expire.return_value.execute.return_value = [
            1,
            1,
        ]
        revoked = set()
        self.cache.exists.side_effect = lambda key: key in revoked
        self.cache.set.side_effect = lambda key, *a, **kw: (
            False if key in revoked else (revoked.add(key) or True)
        )
        for module in (main, security, redis_client):
            p = patch.object(module, "redis_client", self.cache)
            p.start()
            self.addCleanup(p.stop)

    def login(self, name="one"):
        pair = security.issue_pair({"sub": name, "email": name + "@example.org"}, False)
        self.client.cookies.set("access_token", pair[0])
        return pair

    def test_account(self):
        body = {"email": "Joe@Example.org", "password": "a long password"}
        self.assertEqual(self.client.post("/auth/signup", json=body).status_code, 200)
        self.assertEqual(self.client.post("/auth/signin", json=body).status_code, 200)
        self.assertEqual(self.client.post("/auth/signup", json=body).status_code, 400)
        self.assertEqual(
            self.client.post(
                "/auth/signup", json={**body, "password": "é" * 37}
            ).status_code,
            422,
        )
        old = self.client.cookies.get("refresh_token")
        self.assertEqual(self.client.post("/auth/refresh").status_code, 200)
        self.assertNotEqual(old, self.client.cookies.get("refresh_token"))
        with self.assertRaises(main.HTTPException):
            security._decode_token(old, "refresh")
        access = self.client.cookies.get("access_token")
        self.assertEqual(self.client.post("/auth/logout").status_code, 200)
        with self.assertRaises(main.HTTPException):
            security._decode_token(access)

    def test_integration_ownership(self):
        self.assertEqual(self.client.get("/mcp/servers").status_code, 401)
        self.login()
        body = {"name": "Approved", "url": "https://example.org/mcp"}
        for change in [
            {"transport": "stdio"},
            {"url": "http://example.net/mcp"},
            {"headers": {}},
        ]:
            self.assertEqual(
                self.client.post("/mcp/servers", json={**body, **change}).status_code,
                422,
            )
        result = self.client.post("/mcp/servers?user_id=two", json=body)
        self.assertEqual(result.status_code, 201, result.text)
        row = result.json()
        self.assertFalse(row["enabled"])
        self.assertFalse(set(row) & {"headers", "env", "url", "command"})
        self.login("two")
        self.assertEqual(self.client.get("/mcp/servers?user_id=one").json(), [])
        self.assertEqual(
            self.client.delete("/mcp/servers/" + row["id"]).status_code, 404
        )

    def test_chat_access_and_history(self):
        self.login()
        with SessionLocal() as db:
            create_session(db, "s", "one")
            db.add_all(
                [
                    Message(user_id="one", session_id="s", role="user", content=str(i))
                    for i in range(55)
                ]
            )
            db.commit()
        recent = self.client.get("/messages/s").json()
        self.assertEqual((len(recent), recent[-1]["content"]), (50, "54"))
        self.assertEqual(
            len(self.client.get("/messages/s?before=" + str(recent[0]["id"])).json()), 5
        )
        self.login("two")
        self.assertEqual(self.client.get("/messages/s").status_code, 403)
        for sid, expected in [("s", 403), ("", 422), ("mine", 409)]:
            response = self.client.post(
                "/chat/stream",
                json={"session_id": sid, "message": "hello", "file_id": "missing"},
            )
            self.assertEqual(response.status_code, expected)
        self.assertEqual(self.client.delete("/sessions").json()["removed"], 1)
        self.login()
        self.assertEqual(len(self.client.get("/sessions").json()), 1)

    def test_stream_and_regenerate(self):
        self.login()
        body = {"session_id": "a", "message": "question"}
        for index in range(2):
            with patch.object(
                main,
                "chat_stream",
                return_value=iter(["[STATUS: Ready]", "Answer\n" + str(index)]),
            ):
                response = self.client.post(
                    "/chat/stream", json={**body, "regenerate": bool(index)}
                )
                self.assertEqual(
                    [json.loads(line)["type"] for line in response.text.splitlines()],
                    ["status", "text", "done"],
                )
        rows = self.client.get("/messages/a").json()
        self.assertEqual([r["content"] for r in rows], ["question", "Answer\n1"])

    def test_voice_token_and_origin(self):
        from starlette.websockets import WebSocketDisconnect

        access, refresh = self.login()
        for token, origin in [
            (refresh, "http://localhost:3000"),
            (access, "https://example.org"),
        ]:
            self.client.cookies.set("access_token", token)
            with self.assertRaises(WebSocketDisconnect):
                with self.client.websocket_connect(
                    "/ws/voice?session_id=s", headers={"origin": origin}
                ):
                    self.fail("unauthorized socket accepted")

    def test_worker_and_upload(self):
        self.login()
        self.assertEqual(validate("ok.txt", b"hello"), ".txt")
        for name, data in [
            ("bad.pdf", b"fake"),
            ("image.png", b"image"),
            ("empty.txt", b""),
        ]:
            with self.assertRaises(ValueError):
                validate(name, data)
        with (
            patch("ingestion.upload_file", return_value="docs/a.txt"),
            patch("ingestion.publish_pdf_job", side_effect=RuntimeError()),
        ):
            response = self.client.post(
                "/upload", data={"session_id": "s"}, files={"files": ("a.txt", b"ok")}
            )
            self.assertEqual(response.json()["files"][0]["status"], "FAILED")
        with (
            patch("ingestion.upload_file", return_value="docs/b.txt"),
            patch("ingestion.publish_pdf_job", new=AsyncMock()),
        ):
            response = self.client.post(
                "/upload", data={"session_id": "s"}, files={"files": ("b.txt", b"next")}
            )
            doc = response.json()["files"][0]
            self.assertEqual(doc["status"], "QUEUED")
        message = AsyncMock()
        message.body = json.dumps(doc).encode()
        with patch.object(rag_pdf_worker, "run_index", new=AsyncMock(return_value=3)):
            asyncio.run(rag_pdf_worker.process_message(message))
        message.ack.assert_awaited_once()
        self.assertEqual(asyncio.run(dispatch(doc["file_id"])), "COMPLETED")

    def test_migration(self):
        from sqlalchemy import create_engine

        with TemporaryDirectory() as tmp:
            url = "sqlite:///" + str(Path(tmp) / "migration.db")
            with patch("db.DATABASE_URL", url):
                command.upgrade(Config("alembic.ini"), "head")
            self.assertTrue(
                set(Base.metadata.tables)
                <= set(inspect(create_engine(url)).get_table_names())
            )

    def test_backfill_and_filtered_retrieval(self):
        from qdrant_client import QdrantClient, models
        from langchain_core.embeddings import Embeddings
        from workers.backfill_owners import backfill
        from Agent import agent

        class OfflineEmbeddings(Embeddings):
            def embed_documents(self, texts):
                return [[1.0, 0.0] for _ in texts]

            def embed_query(self, text):
                return [1.0, 0.0]

        client = QdrantClient(":memory:")
        client.create_collection(
            "docs",
            vectors_config=models.VectorParams(size=2, distance=models.Distance.COSINE),
        )
        points = []
        for index, fields in enumerate(
            [
                {},
                {"user_id": "two"},
                {"session_id": "other", "user_id": "one"},
                {"file_id": "partial", "user_id": "one"},
            ]
        ):
            meta = {"file_id": "doc", "session_id": "s", "file_hash": "hash", **fields}
            points.append(
                models.PointStruct(
                    id=index,
                    vector=[1.0, 0.0],
                    payload={"metadata": meta, "page_content": "entry-" + str(index)},
                )
            )
        client.upsert("docs", points)
        with SessionLocal() as db:
            create_session(db, "s", "one")
            db.add(
                Document(
                    id="doc",
                    filename="sample.txt",
                    file_hash="hash",
                    file_path="key",
                    session_id="s",
                    status="COMPLETED",
                )
            )
            db.commit()
            self.assertEqual(backfill(db, client), 1)
            self.assertEqual(backfill(db, client, True), 1)
            self.assertEqual(backfill(db, client), 0)
        with (
            patch.object(agent, "qdrant_client", client),
            patch.object(agent, "OpenAIEmbeddings", return_value=OfflineEmbeddings()),
        ):
            state = dict(
                user_id="one", session_id="s", ready_ids=["doc"], user_msg="sample"
            )
            result = agent.rag_node(state)["rag_context"]
            self.assertIn("entry-0", result)
            self.assertEqual(result.count("entry-"), 1)
            with self.assertRaises(ValueError):
                agent.rag_node({**state, "ready_ids": []})
        client.close()

    def test_document_chunking(self):
        import pymupdf
        import rag_services

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "example.pdf"
            pdf = pymupdf.open()
            pdf.new_page().insert_text((40, 60), "Aroma review")
            pdf.save(path)
            pdf.close()
            self.assertIn(
                "Aroma review",
                rag_services.load_document(str(path), ".pdf")[0].page_content,
            )
            txt = Path(tmp) / "example.txt"
            txt.write_text("Paragraph number one. " * 95)
            with (
                patch.object(rag_services, "vector_client"),
                patch.object(rag_services, "QdrantVectorStore") as store,
            ):
                for _ in range(2):
                    self.assertGreater(
                        rag_services.process_document(
                            str(txt), "f", "s", "hash", "u", "file.txt"
                        ),
                        1,
                    )
                first, second = store.return_value.add_documents.call_args_list
                self.assertEqual(first.kwargs["ids"], second.kwargs["ids"])
                self.assertEqual(first.args[0][0].metadata["user_id"], "u")

    def test_error_events_and_outage(self):
        self.login()

        def interrupted(*args, **kwargs):
            yield "partial"
            raise RuntimeError("private error")

        with patch.object(main, "chat_stream", interrupted):
            result = self.client.post(
                "/chat/stream", json={"session_id": "s", "message": "test"}
            )
            self.assertEqual(json.loads(result.text.splitlines()[-1])["type"], "error")
            self.assertNotIn("private error", result.text)
            self.assertEqual(len(self.client.get("/messages/s").json()), 1)
        self.cache.exists.side_effect = main.RedisError()
        self.assertEqual(self.client.get("/auth/me").status_code, 503)

    def test_rate_limit_and_malformed_job(self):
        self.cache.pipeline.return_value.incr.return_value.expire.return_value.execute.return_value = [
            100,
            1,
        ]
        self.assertEqual(
            self.client.post(
                "/auth/signin", json={"email": "one@example.org", "password": "test"}
            ).status_code,
            429,
        )
        msg = AsyncMock()
        msg.body = b"broken"
        asyncio.run(rag_pdf_worker.process_message(msg))
        msg.reject.assert_awaited_once_with(requeue=False)

    def test_validation_and_ready_state(self):
        bad = self.client.post("/auth/signin", json={"email":"invalid", "password":"private-text"})
        self.assertEqual(bad.status_code,422)
        self.assertNotIn("private-text",bad.text)
        with patch.object(main, "qdrant_client") as vector, patch.object(main, "ensure_bucket") as bucket:
            vector.collection_exists.return_value=False
            main.startup()
            vector.create_collection.assert_called_once()
            bucket.assert_called_once()
            self.cache.ping.assert_called_once()

    def test_user_enabled_tools_are_account_scoped(self):
        from mcp_client.manager import mcp_manager
        from types import SimpleNamespace
        self.login()
        body = {"name":"Approved","url":"https://example.org/mcp","enabled":True}
        self.assertEqual(self.client.post("/mcp/servers",json=body).status_code,201)
        tools = [SimpleNamespace(name=name) for name in ["lookup","other"]]
        with patch.object(mcp_manager,"_discover",new=AsyncMock(return_value=tools)):
            self.assertEqual(asyncio.run(mcp_manager.load_tools("one")),tools)
            self.assertEqual(asyncio.run(mcp_manager.load_tools("two")),[])

    def test_gmail_oauth_is_account_scoped_and_requires_site_setup(self):
        self.login()
        status = self.client.get("/mcp/gmail/status")
        self.assertEqual(status.status_code, 200)
        self.assertFalse(status.json()["connected"])
        self.assertFalse(status.json()["configured"])
        self.assertEqual(self.client.get("/mcp/gmail/connect").status_code, 503)

    def test_handbook_workflow(self):
        """Run the real router, graph, grader, prompt and response writer offline."""
        from Agent import agent
        from types import SimpleNamespace as Result
        self.login()
        self.cache.get.return_value = None
        with SessionLocal() as db:
            create_session(db, "book", "one")
            db.add(Document(id="course", filename="course.txt", file_path="key",
                            session_id="book", status="COMPLETED"))
            db.commit()
        with (patch.object(agent,"router_llm") as router, patch.object(agent,"llm") as llm,
              patch.object(agent,"QdrantVectorStore") as store,
              patch.object(agent,"web_search") as search):
            router.invoke.side_effect=[
                Result(content='{"has_docs":true}'),
                Result(content='{"grade":"correct","search_query":""}'),
                Result(content="Course summary"),
                Result(content="[]"),
            ]
            store.return_value.as_retriever.return_value.invoke.return_value=[
                Result(page_content="Due 12 May.", metadata={"source":"course.txt","page":3})]
            llm.stream.return_value=[Result(content="Due "),Result(content="12 May.")]
            response=self.client.post("/chat/stream",json={"session_id":"book","message":"When is it due?","file_id":"course"})
            events=[json.loads(line) for line in response.text.splitlines()]
            self.assertEqual(events[-1]["type"],"done",events)
            self.assertIn("course.txt, Page 4",llm.stream.call_args.args[0][-1].content)
            self.assertEqual(router.invoke.call_count,4)
            search.invoke.assert_not_called()
            self.assertEqual(self.client.get("/messages/book").json()[-1]["content"],"Due 12 May.")

    def test_voice_segments(self):
        from types import SimpleNamespace as Result
        self.login()
        events={}
        listen=MagicMock()
        listen.start=AsyncMock(return_value=True)
        listen.finish=AsyncMock()
        listen.on.side_effect=lambda name,fn:events.update({name:fn})
        speak=MagicMock()
        speak.start=AsyncMock(return_value=True)
        speak.finish=AsyncMock()
        speak.send_text=AsyncMock()
        speak.flush=AsyncMock()

        async def send(_):
            for text,last in [("first",False),("second",True)]:
                result=Result(is_final=True,speech_final=last,
                              channel=Result(alternatives=[Result(transcript=text)]))
                await events[main.LiveTranscriptionEvents.Transcript](None,result)
        listen.send=send
        with patch.object(main,"deepgram") as provider, patch.object(main,"chat_stream",return_value=iter(["OK."])):
            provider.listen.asynclive.v.return_value=listen
            provider.speak.asyncwebsocket.v.return_value=speak
            with self.client.websocket_connect("/ws/voice?session_id=voice&response_mode=voice",headers={"origin":"http://localhost:3000"}) as ws:
                self.assertEqual(ws.receive_json(), {"type": "ready"})
                ws.send_bytes(b"audio")
                self.assertEqual(ws.receive_json()["text"],"first second")
                self.assertEqual(ws.receive_json()["type"],"llm_token")
                self.assertEqual(ws.receive_json()["type"],"agent_done")
                ws.send_json({"type":"close"})
            speak.send_text.assert_awaited_once_with("OK.")

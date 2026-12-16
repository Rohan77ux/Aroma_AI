# 🧠 Aroma AI

**Aroma AI** is an intelligent, multi-agent AI assistant designed to solve the limitations of standard chatbots. It seamlessly combines **Conversational Chat**, **RAG (Retrieval-Augmented Generation)** on user-uploaded documents, **Real-Time Voice Interaction**, **Web Searching & Scraping**, and **Dynamic Tool Calling via the Model Context Protocol (MCP)**.

Built with a fast, modern stack, Aroma AI provides a unified platform where you can interact via text or voice, ask questions about your private files, and extend the AI's capabilities on the fly.

---

## ✨ Major Features

- 💬 **Conversational Chat with Token Streaming** — Fast, GPT-powered Q&A with token-by-token streaming responses for a highly responsive UI.
- 📄 **PDF-to-Answers (RAG)** — Upload PDF, TXT, or DOCX documents. Uses PyMuPDF for layout-aware extraction, MMR retrieval, and OpenAI embeddings to ground answers in your private data.
- 🎤 **Real-Time Voice Interaction** — Speak directly to the assistant. Audio is downsampled in the browser, streamed via WebSocket to the backend, transcribed using Deepgram (Nova-2), and processed through the agent pipeline.
- 🌐 **Web search and extraction** — Tavily processes public links supplied by the user and handles web queries.
- 🛠️ **MCP integrations** — Add user-owned public HTTPS MCP servers, inspect discovered tools, and enable selected servers for chat. Optional bearer tokens are encrypted at rest.
- 🧠 **Cross-Session User Memory** — The AI extracts important facts about you (e.g., preferences, current projects) and remembers them across different sessions using Redis.
- ⚡ **Async Document Processing** — Document ingestion happens asynchronously via a RabbitMQ job queue, ensuring the app stays responsive even when processing large PDFs.

---

## 🧰 Tech Stack

| Component | Technology | Description |
|-----------|------------|-------------|
| **Backend Framework** | FastAPI (Python) | Async-first, WebSockets, OpenAPI auto-docs |
| **Agent Orchestration** | LangGraph | Multi-step, stateful directed graphs for conditional routing |
| **Frontend** | Next.js 16, React 19, TailwindCSS 4 | Modern React framework with a glassmorphism UI |
| **LLM & Embeddings** | OpenAI | `gpt-4.1-mini` for chat and routing; `text-embedding-3-small` for RAG |
| **Vector Database** | Qdrant | Fast similarity search with MMR and payload filtering |
| **Relational Database** | PostgreSQL 17 | Core storage (users, sessions, messages, MCP configs) |
| **Cache & Memory** | Redis | Fast context retrieval and memory with a rolling 30-day expiry |
| **Message Queue** | RabbitMQ | Async background processing for document ingestion |
| **Object Storage** | MinIO | S3-compatible storage for uploaded user documents |
| **Voice STT** | Deepgram | Real-time speech-to-text via WebSocket |
| **Web Search** | Tavily API | Advanced, AI-optimized web search |

---

## 🏗️ System Architecture

```mermaid
flowchart TD
    subgraph Client["🖥️ Frontend (Next.js)"]
        UI[Chat UI / Voice UI]
    end

    subgraph API["⚡ FastAPI Backend"]
        AUTH[Auth Endpoints]
        CHAT["/chat/stream"]
        UPLOAD["/upload"]
        VOICE["/ws/voice"]
        MCP_API["/mcp/*"]
        SESSIONS["/sessions, /messages"]
    end

    subgraph Agent["🧠 LangGraph Agent"]
        ROUTER[Router Node]
        RAG[RAG Node]
        SCRAPE[URL Scrape Node]
        SEARCH[Web Search Node]
        ANSWER[Answer Node]
    end

    subgraph Data["💾 Data Layer"]
        PG[(PostgreSQL)]
        REDIS[(Redis)]
        QDRANT[(Qdrant)]
        MINIO[(MinIO)]
        RABBIT[(RabbitMQ)]
    end

    subgraph Worker["👷 Background Worker"]
        PDF_WORKER[RAG PDF Worker]
    end

    subgraph External["🌐 External APIs"]
        OPENAI[OpenAI API]
        DEEPGRAM[Deepgram API]
        TAVILY[Tavily Search]
        MCP_SERVERS[MCP Servers]
    end

    UI --> AUTH & CHAT & UPLOAD & VOICE & MCP_API & SESSIONS

    CHAT --> ROUTER
    VOICE --> ROUTER

    ROUTER -->|has_docs| RAG
    ROUTER -->|has_urls| SCRAPE
    ROUTER -->|needs_search| SEARCH
    ROUTER -->|simple query| ANSWER

    RAG -->|urls in doc| SCRAPE
    RAG -->|no urls| ANSWER
    SCRAPE --> ANSWER
    SEARCH --> ANSWER

    RAG --> QDRANT
    ANSWER --> OPENAI
    ANSWER --> REDIS
    SEARCH --> TAVILY
    SCRAPE --> TAVILY
    VOICE --> DEEPGRAM
    ANSWER --> MCP_SERVERS

    UPLOAD --> MINIO
    UPLOAD --> PG
    UPLOAD --> RABBIT

    RABBIT --> PDF_WORKER
    PDF_WORKER --> MINIO
    PDF_WORKER --> QDRANT
    PDF_WORKER --> PG
```

---

## 🔄 Data Flow Structure

### 1. Chat & Orchestration Flow
When a user sends a message, it enters the **LangGraph** pipeline:
1. **Router Node**: Classifies the query (e.g., does it contain URLs? Does it need web search? Are there attached documents?).
2. **Context Gathering**: Depending on the classification, it triggers the **RAG Node**, **Web Search Node**, or **URL Scrape Node**.
3. **Answer Node**: Combines the original message, chat history from Redis, cross-session user memory, gathered context, and available MCP tools. The LLM generates the response and streams it back to the client token-by-token.

### 2. Document Upload (RAG) Flow
1. User uploads a file. It gets saved to **MinIO**, logged in **PostgreSQL** as `UPLOADED`, and an async job is pushed to **RabbitMQ**.
2. A background worker consumes the job, extracts the text using layout-aware PyMuPDF, chunks it, generates embeddings via OpenAI, and stores the vectors in **Qdrant**.
3. The file is now ready for fast, semantic querying.

### 3. Voice Pipeline Flow
1. The browser captures audio, downsamples it to 16kHz via an `AudioWorklet`, and streams binary PCM frames over a WebSocket.
2. The FastAPI backend forwards this stream to **Deepgram** for real-time STT.
3. Upon detecting a complete utterance, the text is routed through the standard LangGraph pipeline, and the response is streamed back.

### 4. MCP (Model Context Protocol) Flow
1. Each signed-in user may register a public HTTPS Streamable HTTP MCP endpoint and optionally supply a bearer token. Local, private and non-HTTPS destinations are rejected.
2. Test a server to discover its tools, then explicitly enable it for chat. Tool names are namespaced by server. The service receives relevant chat context when a tool runs. Legacy process launch and user-defined headers are disabled.
3. Gmail uses Google OAuth with the read-only Gmail scope. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `GOOGLE_OAUTH_REDIRECT_URI`. Register the redirect URL in the Google Cloud OAuth client and enable the Gmail API. Aroma stores the per-user refresh token encrypted using `JWT_SECRET`. Gmail search and read tools appear in chat only for connected accounts. Sending or modifying mail is not enabled.
3. LangGraph can invoke approved tools asynchronously. Tool-enabled replies arrive as a complete message. Ordinary chat streams newline-delimited JSON events.

---

## 🚀 Getting Started

### Prerequisites
Use Python 3.12, Node 22.23, Docker Compose, and keys for OpenAI, Tavily and Deepgram. Start in the repository root. For a fresh installation copy `.env.example` to `.env` only if it does not exist. Set all secrets locally. Use independent random values, for example from `openssl rand -hex 32`. Keep the passwords in service URLs consistent with Compose. Never commit the filled file.

### 1. Infrastructure and upgrades
Back up existing data before a rollout. The updated Compose configuration binds ports to loopback, enables Redis persistence and requires Redis and Qdrant credentials. Recreate those services with matching settings. Review existing broker and database accounts separately because initialization variables do not rotate existing accounts. Production needs TLS, private networking, HTTPS origins, `AROMA_ENV=production`, `COOKIE_SECURE=true` and `MINIO_SECURE=true`. Set the frontend build variable `NEXT_PUBLIC_API_URL` to the API origin.

```bash
docker compose --env-file .env -f docker/docker-compose.yml up -d
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### 2. Database and services
Use Alembic for schema management. If the database came from create_tables.py, first reconcile it with the migration history in staging. The upgrade disables existing integrations for review. Resolve any duplicate pending session and digest pairs before upgrading. Stop writers while applying the upgrade.

```bash
alembic upgrade head
python -m workers.backfill_owners
# After checking the preview against a backup, update matching legacy vectors
python -m workers.backfill_owners --apply
uvicorn main:app --reload
# In a separate activated terminal
python -m workers.rag_pdf_worker
```

Old sessions require a fresh sign-in. Old vectors without a matching SQL owner, file ID, session ID and digest remain inaccessible. Investigate or reindex them before relying on document answers.

### 3. Frontend Setup
```bash
cd frontend
npm ci
npm run dev
```
Open `http://localhost:3000` in your browser. Webpack is used for development and production. The Geist fonts ship locally.

### Checks and guides

Run `python -B -m unittest discover -s tests` from the root. In frontend run `npm run lint` and `npm run build`. The optional browser test requires Playwright and its Chromium browser. Run `python tests/browser_check.py` from the root after building. These tests use isolated data. Repeat the provider checks in staging.

See [repair notes](docs/repairs.md) and [the technical guide](docs/guide.md). Rebuild both PDFs with `python docs/render.py` after editing their Markdown sources.

---

## 📂 Project Structure

```
Aroma-Ai/
├── Agent/                 # LangGraph multi-agent logic and node definitions
├── alembic/               # Database migrations (Postgres)
├── crud/                  # Database operations (Users, Sessions, Messages, Docs)
├── docker/                # Docker Compose for Qdrant, Redis, Postgres, etc.
├── frontend/              # Next.js 16 + Tailwind client
├── mcp_client/            # MCP server manager, router, cache, and schema
├── models/                # SQLAlchemy database models
├── rag_rabbitmq/          # RabbitMQ producer for document queueing
├── workers/               # Background consumer for PDF processing
├── main.py                # FastAPI entry point & API endpoints
├── db.py                  # Database connection & pooling
├── tools.py               # Web search & scraping utility functions
├── rag_services.py        # PDF extraction, embedding, and Qdrant integration
└── redis_client.py        # Chat history & cross-session memory management
```

---

## 📄 License
This project is currently unlicensed. Add a license file if you plan to open-source it.

## 👤 Author
**Rohan** — [GitHub](https://github.com/Rohan77ux)

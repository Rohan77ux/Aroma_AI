# 🧠 Aroma AI

**Aroma AI** is an intelligent, multi-agent AI assistant designed to solve the limitations of standard chatbots. It seamlessly combines **Conversational Chat**, **RAG (Retrieval-Augmented Generation)** on user-uploaded documents, **Real-Time Voice Interaction**, **Web Searching & Scraping**, and **Dynamic Tool Calling via the Model Context Protocol (MCP)**. 

Built with a fast, modern stack, Aroma AI provides a unified platform where you can interact via text or voice, ask questions about your private files, and extend the AI's capabilities on the fly.

---

## ✨ Major Features

- 💬 **Conversational Chat with Token Streaming** — Fast, GPT-powered Q&A with token-by-token streaming responses for a highly responsive UI.
- 📄 **PDF-to-Answers (RAG)** — Upload PDF, TXT, or DOCX documents. Uses PyMuPDF for layout-aware extraction, MMR retrieval, and OpenAI embeddings to ground answers in your private data.
- 🎤 **Real-Time Voice Interaction** — Speak directly to the assistant. Audio is downsampled in the browser, streamed via WebSocket to the backend, transcribed using Deepgram (Nova-2), and processed through the agent pipeline.
- 🌐 **Web Search & Scraping** — Real-time information access using Tavily for search and a two-tier strategy (BeautifulSoup + Playwright fallback) to scrape content, including JS-rendered sites.
- 🛠️ **MCP (Model Context Protocol) Integration** — Register custom tools or APIs as MCP servers (HTTP, SSE, or STDIO). Aroma dynamically loads these as LangChain tools during conversations.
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
| **Cache & Memory** | Redis | Fast context retrieval and permanent cross-session memory |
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
1. Users register external servers/APIs in the MCP settings UI.
2. During a chat, the backend queries the database for enabled MCP servers and connects to them (via HTTP, SSE, or STDIO).
3. The discovered tools are dynamically injected into a ReAct agent, allowing the LLM to call your custom tools organically to solve queries.

---

## 🚀 Getting Started

### Prerequisites
- Node.js 18+
- Python 3.10+
- Docker & Docker Compose (for infrastructure)
- API Keys: OpenAI, Deepgram, Tavily

### 1. Start Infrastructure (Docker)
Ensure you have Docker installed, then spin up PostgreSQL, Redis, Qdrant, RabbitMQ, and MinIO:
```bash
cd docker
docker compose up -d
```

### 2. Backend Setup
```bash
# Set up Python environment
python -m venv venv
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Configure environment variables
cp .env.example .env
# Edit .env with your real API keys

# Initialize the database tables
alembic upgrade head
# Or alternatively run: python create_tables.py

# Start the FastAPI server
uvicorn main:app --reload

# Start the background PDF worker (in a new terminal)
python -m workers.rag_pdf_worker
```

### 3. Frontend Setup
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:3000` in your browser.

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

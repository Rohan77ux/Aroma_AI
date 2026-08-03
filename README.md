# 🧠 Aroma AI

**A GPT-powered assistant that answers questions, responds via voice, and lets you upload PDFs to get answers grounded in your documents.**

Aroma AI is a LangGraph-based multi-agent RAG (Retrieval-Augmented Generation) voice assistant, combining a FastAPI backend with a Next.js frontend for a fast, streaming, voice-first chat experience.

---

## ✨ Features

- 💬 **Conversational Chat** — GPT-powered Q&A with token-level streaming responses
- 📄 **PDF-to-Answers** — Upload documents and query them via RAG (Retrieval-Augmented Generation)
- 🎤 **Voice Interaction** — Speak to Aroma AI and get spoken responses back (Deepgram STT/TTS)
- 🖼️ **Image Generation** — CNN-backed image generation pipeline
- 🛠️ **Tool & MCP Integration** — Dynamic per-user MCP (Model Context Protocol) registry for connecting external tools
- ⚡ **Real-time Voice Pipeline** — WebSocket-based streaming for low-latency voice responses

---

## 🏗️ System Architecture

```mermaid
flowchart TD

    %% ================= CORE =================
    A[Aroma AI Core]

    %% ================= CHAT =================
    subgraph CHAT_LAYER [💬 Chat Engine]
        D[Normal Chat]
        E[OpenAI API Calling]
        F[(Postgres)]
        G[(Redis Cache)]

        D --> E
        E --> F
        E --> G
    end

    %% ================= RAG =================
    subgraph RAG_LAYER [📚 RAG Pipeline]
        I[RAG Integration]
        J[(Qdrant Vector DB)]

        I --> J
    end

    %% ================= VOICE =================
    subgraph VOICE_LAYER [🎤 Voice AI]
        K[Voice Integration]
        L[Deepgram API]

        K --> L
    end

    %% ================= IMAGE =================
    subgraph IMAGE_LAYER [🖼️ Image Generation]
        M[Image Generation]
        N[CNN + Image Generator]

        M --> N
    end

    %% ================= TOOLS =================
    subgraph TOOL_LAYER [🛠️ External Tools]
        O[API Integration]
        P[3rd Party Tools / MCP]

        O --> P
    end

    %% ================= CONNECTIONS =================
    A --> D
    A --> I
    A --> K
    A --> M
    A --> O

    %% ================= STYLING =================
    classDef core fill:#ff9800,stroke:#333,color:#fff
    classDef db fill:#4caf50,stroke:#333,color:#fff
    classDef api fill:#2196f3,stroke:#333,color:#fff
    classDef service fill:#9c27b0,stroke:#333,color:#fff

    class A core
    class F,G,J db
    class E,L,P api
    class D,I,K,M,O,N service
```

---

## 🧰 Tech Stack

| Layer | Technology |
|---|---|
| **Frontend** | Next.js, TypeScript |
| **Backend** | FastAPI (Python) |
| **Agent Orchestration** | LangGraph (multi-agent), MultiServerMCPClient |
| **Vector Store** | Qdrant |
| **Cache / Session Memory** | Redis |
| **Relational DB** | PostgreSQL (via Alembic migrations) |
| **LLM / Embeddings** | OpenAI |
| **Voice (STT/TTS)** | Deepgram |
| **Image Generation** | CNN-based generator |

---

## 📁 Project Structure

```
Aroma-Ai/
├── Agent/            # LangGraph multi-agent RAG logic
├── alembic/           # Database migrations (Postgres)
├── crud/               # CRUD operations
├── docker/            # Docker configuration
├── frontend/          # Next.js + TypeScript client
├── models/            # DB models / schemas
├── main.py             # FastAPI entrypoint
├── db.py                # Database connection setup
├── redis_client.py     # Redis client/session config
├── create_tables.py    # DB table initialization
├── alembic.ini          # Alembic config
└── requirements.txt    # Python dependencies
```

---

## 🚀 Getting Started

### Prerequisites
- Python 3.10+
- Node.js 18+
- PostgreSQL, Redis, and Qdrant running (locally or via Docker)
- OpenAI API key
- Deepgram API key

### Backend Setup

```bash
# Clone the repo
git clone https://github.com/Rohan77ux/Aroma-Ai.git
cd Aroma-Ai

# Install Python dependencies
pip install -r requirements.txt

# Set up environment variables
cp .env.example .env   # add your API keys and DB URLs

# Run DB migrations
alembic upgrade head

# Start the backend
uvicorn main:app --reload
```

### Frontend Setup

```bash
cd frontend
npm install
npm run dev
```

### Docker (optional)

```bash
docker compose up --build
```

---

## 🔑 Environment Variables

Create a `.env` file with the following (adjust as needed):

```
OPENAI_API_KEY=
DEEPGRAM_API_KEY=
DATABASE_URL=
REDIS_URL=
QDRANT_URL=
```

---

## 🗺️ Roadmap

- [ ] Expand MCP tool registry with more third-party integrations
- [ ] Improve voice pipeline latency
- [ ] Add multi-document RAG collections per user
- [ ] Deploy production Docker images

---

## 📄 License

This project is currently unlicensed. Add a license file if you plan to open-source it.

---

## 👤 Author

**Rohan** — [GitHub](https://github.com/Rohan77ux)

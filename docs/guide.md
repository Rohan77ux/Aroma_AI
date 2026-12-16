# From basics to advanced

## How Aroma works
A practical guide to the code behind the chat window. Follow one document from upload to a spoken answer, then learn how to test the individual decisions that make the answer possible.

### Start with a question
Imagine a fictional course handbook. Page four says that the final project is due on 12 May. Page nine says that a seven-day extension requires approval. You upload the handbook and ask, "When is the project due, and can I submit it late?"
A useful answer should state the date, describe the approval condition and distinguish a possible extension from an automatic one. If the handbook does not specify who approves an extension, the assistant should say so. This is a teaching example, not a real provider transcript.

### Read in three passes
Pages 2 to 5 introduce the interface, server, sign-in and database. Pages 6 to 11 follow the file through storage, extraction, vector search and the AI workflow. Pages 12 to 16 cover streaming, memory, voice, integrations and operations. Page 17 gives practical debugging exercises.
Use the PDF bookmarks to jump to a topic. Each chapter names the relevant files and gives a question or check you can try on disposable data.

### The essential idea
Aroma is a web application that coordinates several specialist services. A language model generates words. A search system selects relevant passages. A database tracks which account owns them. The web interface displays results while the server is still working.
> Browser  ->  FastAPI  ->  retrieval and tools  ->  model  ->  browser

### What this guide describes
This edition follows the repaired working tree. The separate corrections report explains historical bugs, migration requirements and which behaviors were verified locally. Example answers, numerical vectors and timings in this guide are illustrative.
File starting points  /  README.md, frontend/app/page.tsx, main.py, Agent/agent.py

## 01   The system in one picture
An application can have one visible window and several independent programs running behind it.

### What runs where
The browser draws the interface and captures microphone input. Next.js builds the React application. FastAPI is the Python service that receives requests, checks identity, reads database records and coordinates work. A separate Python worker handles expensive document processing.
A service is a program reached through a defined interface. Separating responsibilities allows chat requests to continue while a document is still being prepared.
> Chat      Browser -> FastAPI -> LangGraph -> OpenAI -> browser
> Upload    Browser -> FastAPI -> MinIO and SQL -> RabbitMQ
> Index     RabbitMQ -> worker -> text -> embeddings -> Qdrant
> Voice     Microphone -> WebSocket -> Deepgram -> chat -> speech

### Why there are five storage and messaging services
PostgreSQL keeps structured records such as the owner, filename and processing status. MinIO keeps the actual file bytes. Qdrant searches numerical representations of passages. Redis stores short-lived state and selected memories. RabbitMQ carries jobs between the API and the worker.
The same document can appear in three forms. The PDF is an object, its status is a database row, and its searchable passages are vector points. A successful object upload alone cannot answer the handbook question.

### External providers
OpenAI supplies language generation and text embeddings. Deepgram transcribes speech and generates audio. Tavily handles web search and page extraction. Approved MCP servers may add tools. Which providers receive data depends on the route taken for a particular request.
Local storage does not imply local inference. Document text, questions or selected context may be sent to remote providers. Review permissions and retention terms before using sensitive data.

### Trace it yourself
Open the browser Network panel in a development session. Compare the request that lists conversations with the one that sends a message. One returns a list. The other can deliver several events over time.
File locations  /  docker/docker-compose.yml, main.py, workers/rag_pdf_worker.py

## 02   React, Next.js and the browser
The frontend is the part a person sees. Its main job is to keep the visible screen consistent with the current account and request.

### Components and state
A React component is a function that describes part of a page. Home checks whether the user is signed in. AuthScreen owns the login form. Workspace manages the selected conversation, draft, files, message list and microphone. ChatMessage renders one entry.
State is information that affects rendering. Typing updates the draft. Choosing a conversation replaces the message list. A ref holds an object that should survive renders without triggering a new render, such as an audio connection or an AbortController.

### Server and client responsibilities
Next.js uses the app directory to organize pages and layout. The root layout provides metadata and locally bundled Geist fonts. The interactive page declares use client because it needs browser events, microphone access and React hooks. The Python API remains responsible for deciding which data a person may read.
TypeScript describes expected shapes before the app runs. A Message contains a role, content and an ID. Static types catch many programming mistakes. Real network inputs still need validation on the server.

### User experience at different sizes
Tailwind classes control spacing, text, colors and responsive visibility. Large screens show a dedicated history panel. Smaller layouts move history into navigation. The same list supplies both views, so filtering by title should return the same results.
The composer is a textarea. Enter sends a message, Shift+Enter adds a line and active keyboard composition is respected. The file picker and drop handler share file checks. A modal dialog holds integration settings.

### A race you can observe
Suppose a response for chat A arrives after you open chat B. The old request must lose permission to update the view. The workspace cancels the stream, compares request versions and ignores events from previous sockets. A new account receives a fresh component instance.
File locations  /  frontend/app/page.tsx, auth.tsx, layout.tsx, integrations.tsx, globals.css

## 03   HTTP, FastAPI and identity
HTTP is a request and response protocol. An API defines the paths, input fields, expected results and errors that two programs agree to use.

### One request, step by step
The login screen sends email and password to POST /auth/signin. Pydantic checks the incoming data shape. The backend normalizes the email and finds the account. bcrypt compares the submitted password with its stored salted hash. A successful result creates two signed tokens.
A hash is a one-way representation. A salt gives otherwise identical passwords different stored values. The chosen bcrypt implementation limits input to 72 bytes. Some characters occupy multiple bytes, so the code also measures the UTF-8 representation.
> POST /auth/signin -> verify password -> set cookies -> GET /auth/me

### What a JWT proves
A JSON Web Token carries claims. In Aroma, sub identifies the user, type distinguishes access from refresh, exp gives the deadline, jti identifies one token and sid groups the login session. HS256 uses a secret to sign the claims. Signing makes changes detectable. Anyone holding a token may still be able to read its claims.
The server puts tokens into HttpOnly cookies. Browser JavaScript cannot read those cookie values directly. The browser sends them on applicable requests. The refresh cookie is restricted to the authentication path.

### Expiry and renewal
The access token lasts at most 15 minutes. The normal refresh deadline is one hour. Remember me changes it to seven days. Refresh spends one token and issues a replacement without extending that original deadline. Redis tracks revocation and limits repeated requests.
If a page reload happens at minute 16, the browser first checks the session, then tries one refresh and retries the original check. An expired refresh token sends the person back to login.

### Authentication and authorization
Authentication identifies the account. Authorization asks whether that account owns this particular conversation or integration. The server must check both. A valid login alone does not grant access to someone else's file.
File locations  /  security.py, crud/user.py, main.py, frontend/app/client.ts

## 04   SQL records and transactions
PostgreSQL stores durable facts. SQLAlchemy lets Python code work with those facts as objects and queries.

### The main relationships
A user owns conversations. Each conversation has a session ID, title and creation time. Messages store a role, text and conversation ID. A document row records its object key, hash, status and number of chunks. An integration row associates an approved server with an account.
> User -> sessions -> messages
> User -> sessions -> documents -> object key and vector metadata
> User -> MCP server settings
These are application relationships. The database enforces some directly, such as the message-to-session foreign key. Other links depend on explicit queries. A SQLAlchemy database session is a unit of database work. A chat session is the user's conversation. They share a name but have different lifetimes.

### Transactions and concurrency
A transaction groups database changes so the database can commit them together or roll them back. Two requests may try to create the same conversation at once. The code handles a uniqueness conflict, reloads the row and checks its owner again.
When reserving an upload, a row lock coordinates competing requests for the same chat. A partial unique index also restricts simultaneous pending rows with the same session and digest. A failed row may be retried.

### How history pagination works
Messages have increasing integer IDs. For a chat with IDs 1 through 55, descending order with a limit of 50 selects 55 through 6. Reversing that result renders 6 through 55 in reading order. A second query before ID 6 returns 1 through 5.
This is cursor pagination. The first visible ID marks where to continue. Newly arriving messages do not shift the older page boundary.

### Why migrations matter
Alembic stores schema changes in ordered revisions. The new migration creates the integrations table when missing and adds the pending-upload index. Existing integrations are disabled for review. Check the database's current revision before applying changes.
File locations  /  db.py, models/, crud/, alembic/versions/

## 05   Uploading and validating a file
An upload is a transfer of bytes. A searchable document requires additional work after that transfer finishes.

### Multipart requests
The browser collects up to five files and a session identifier in FormData. The HTTP request carries multiple parts. FastAPI exposes each upload through an UploadFile object. The server checks the authenticated owner and reads a bounded amount of data.
The interface accepts PDF, TXT and DOCX. It limits individual files to 10 MiB, plain text to one million bytes and the selected batch to 30 MiB. The API caps the multipart body at 32 MiB to allow for form overhead.

### Looking beyond a filename
A filename can be wrong. The server checks a PDF signature, decodes text as UTF-8 and examines the ZIP structure inside a DOCX file. It limits the expanded archive size and number of entries. A later parser checks that usable text exists.
These checks reduce accidental and resource-intensive failures. They cannot prove every file is safe. The indexing process also needs operating-system resource controls and current parser versions in production.

### Fingerprints and object storage
SHA-256 maps the file bytes to a fixed-size digest. The upload code looks for the same digest within the same conversation. An identical handbook under another filename can reuse its record. Changing even one byte usually changes the digest.
MinIO is object storage. It stores the PDF under a generated key such as docs/<file-id>.pdf. The filename shown to the person is stored separately. This keeps user-supplied names out of local storage paths.

### What the browser should do
The API returns one result per file. The browser follows all selected IDs, including duplicates. It waits for every file to reach COMPLETED. A rejection, failure or timeout stops the document question. An already submitted background job can continue after the browser stops waiting.
File locations  /  frontend/app/client.ts, main.py, ingestion.py, minio_client.py

## 06   RabbitMQ and background work
A queue lets the API hand off an expensive task without requiring an open upload request for the entire indexing operation.

### Producer, exchange, queue and consumer
The producer publishes a persistent message to the pdf_exchange direct exchange. A direct exchange routes a message by its routing key. The default key pdf.process maps to the durable pdf_processing queue. The worker is the consumer.
The message includes identifiers and metadata. The PDF remains in MinIO. The worker looks up the file in SQL and reads its stored object key. That keeps the database in control of which object is processed.
> UPLOADED -> QUEUED -> PROCESSING -> COMPLETED
> A failed publish or exhausted processing attempts -> FAILED

### Acknowledgements
An acknowledgement tells RabbitMQ that the consumer has finished with a message. A worker may stop after writing results but before acknowledgement. The broker can then deliver the same job again. This is why the application must tolerate repeated delivery.
The worker checks the stored state, skips completed jobs and commits a terminal status before acknowledging processing. It rejects malformed messages. Database problems can cause delayed requeue. Indexing errors get up to three attempts.

### A timing example
Suppose a quick worker starts processing before the API finishes recording that it published a job. An unconditional update could send the document backward from PROCESSING to QUEUED. The API now updates only a row still marked UPLOADED.
If the API stops after saving an upload but before publishing, the worker periodically checks older UPLOADED records and tries to dispatch them. SQL and RabbitMQ are independent systems. This recovery mechanism reduces a gap between their writes.

### Throughput and limits
The worker prefetch count is two. This limits how many unacknowledged jobs the broker can send to one consumer at a time. Each indexing subprocess has a 180-second attempt deadline. More workers increase throughput and also increase memory use, model traffic and cost.
File locations  /  rag_rabbitmq/producer.py, workers/rag_pdf_worker.py, workers/index_document.py

## 07   Turning documents into passages
A retrieval system can only find what its extraction and splitting steps preserve.

### PDF layout
A PDF describes where to draw text. A single logical sentence can be split across multiple positioned spans. PyMuPDF exposes pages, blocks, lines and spans. Aroma sorts spans within a line by horizontal position and measures the space between their bounding boxes.
If two adjacent spans contain "Final" and "project", the gap helps decide whether to insert a space. Without this step, search might see "Finalproject". The method is a layout heuristic. Tables and complex columns can still come out in the wrong reading order.

### Text formats and scans
The TXT branch reads UTF-8 text. DOCX extraction uses docx2txt. The PDF branch creates a document per page with its page index. A scanned page may contain only an image. Optical character recognition, or OCR, would convert that image into text. Aroma currently requires a text layer.
The current limits include 300 PDF pages, one million extracted characters and 1,500 chunks. Empty output stops ingestion so a blank index cannot silently appear ready.

### Recursive character splitting
A recursive splitter tries natural boundaries such as paragraph breaks, newlines and spaces before cutting more aggressively. Aroma targets at most 1,000 characters per passage with a desired overlap of 100. Both are character counts. The model processes tokens, which may represent words or word fragments.
> Passage A   ... The project is due on 12 May. Extensions require ...
> Passage B   ... Extensions require approval and last seven days ...
Overlap can help keep a rule and its qualifier together. Natural split points can change the actual overlap. Larger chunks preserve more context but cost more to send. Smaller chunks can improve precision while losing qualifications.

### Metadata
Each passage carries an owner, session, file ID, digest and source name. PDF page indexes begin at zero in storage. The agent adds one for human-readable page labels.
File locations  /  rag_services.py, workers/index_document.py

## 08   Embeddings and vector search
An embedding represents a passage as numbers. Similar language and meaning often produce vectors pointing in similar directions.

### From text to a point
Aroma sends chunks to the text-embedding-3-small model. Its configured Qdrant collection expects 1,536 numbers per point. Each point also carries the passage text and its metadata. At question time the system embeds the question in the same vector space.
A question about submitting late may be close to a passage about extension rules even if the word "late" never appears. This is semantic retrieval. It can also miss precise names, numbers or exceptions, so inspect retrieved passages when accuracy matters.

### A two-dimensional teaching example
Cosine similarity compares directions. Divide the dot product by the product of both vector lengths. Larger values indicate a closer direction. Real vectors have many more dimensions.
> cosine(q, d) = dot(q, d) / (length(q) * length(d))
> q = (1, 0)      A = (0.8, 0.6)      B = (0, 1)
Both candidates have length one. The dot product with A is 0.8 and the dot product with B is zero. Candidate A ranks higher for this toy query. A score of 0.8 is not an 80 percent probability that the passage is correct.

### Why IDs are deterministic
The indexer uses a UUID derived from the file ID and chunk position. When the same job runs again, the same positions receive the same identifiers. Writing those points updates them instead of multiplying identical entries. A completion record in SQL determines whether the file is eligible for chat.

### Filtering comes before ranking
Aroma sends Qdrant three restrictions. The owner must match the authenticated account. The session must match the active conversation. The file ID must belong to the completed set authorized by SQL. A highly similar passage outside those restrictions is ineligible.
File locations  /  storage.py, main.py startup and ready_files, rag_services.py, Agent/agent.py

## 09   RAG and diverse retrieval
Retrieval-augmented generation, or RAG, selects relevant evidence at question time and includes it in the model's input.

### What the model receives
The handbook is split, embedded and indexed before you ask a question. A later request retrieves a selection of passages. The model sees the question, relevant conversation context and this evidence. The upload does not retrain the model or permanently change its weights.
RAG can make private, current or specialized information available without sending the entire handbook every turn. Its central limitation is selection. A fluent answer can still be wrong if the search missed a critical passage.

### Maximal marginal relevance
Straight similarity ranking may return the same deadline repeated across multiple pages. Maximal marginal relevance, or MMR, rewards relevance to the query while penalizing similarity to already selected passages. Aroma requests 20 candidates and selects up to eight per retrieval pass. The balance parameter is 0.5.
> score = 0.5 * relevance - 0.5 * highest similarity to a chosen passage
Suppose the first selected passage states the deadline. A near-copy has relevance 0.90 and redundancy 0.95, giving -0.025. An extension clause has relevance 0.76 and redundancy 0.30, giving 0.23. The clause wins the next spot. This example illustrates why a slightly less similar passage can improve the answer.

### The second search
The current implementation performs another search for profile links and portfolio terms. This helps with resumes where a personal link is separated from a work-history passage. It can add irrelevant context to a course handbook. The agent merges the two lists and removes duplicate text.
A useful experiment is to compare one pass with two on a fixed collection. Count how often the expected page appears, how much context the model receives and how response time changes.

### Grounding
A good handbook answer should connect the date to page four and the approval condition to page nine. The prompt includes source and page labels, but the application does not independently validate every generated citation.
File locations  /  Agent/agent.py rag_node and _build_messages

## 10   LangGraph and corrective RAG
LangGraph organizes the sequence of decisions before answer generation. A graph is a collection of processing steps connected by rules.

### State, nodes and edges
ChatState describes the shared information for a turn. Fields include the user message, conversation, ready file IDs, routing flags, retrieved evidence and search results. A node reads that state and returns updates. An edge chooses which node receives the updated state.
The router asks a lower-temperature model to classify the request. Temperature affects sampling variability. The router uses zero for more consistent decisions. The answer model uses 0.7 for more varied wording. Neither setting guarantees correctness.
> router_node -> rag_node -> crag_grader_node -> optional web step
> router_node -> url_scrape_node or web_search_node or finish

### Corrective retrieval
Corrective RAG, abbreviated CRAG, checks whether the selected document context is enough. Aroma asks a model to classify the evidence as correct, incorrect or ambiguous. The grader can produce an improved search query. Conditional edges use the grade and search flags to decide whether to seek outside context.
When the router explicitly sees a newly attached file, the document branch takes priority. If document retrieval itself cannot produce authorized content, generation stops with an error. That is different from a valid search that finds weak evidence.

### A decision with consequences
The handbook might omit a deadline for a particular academic year. A web result from another year could be misleading. An improved response should identify what the handbook says and what remains uncertain. The grade is a model judgment, so the developer should evaluate false positives and false negatives on representative questions.

### Inspecting a turn
The graph yields node updates. The streaming generator uses those updates to report progress before collecting the context and generating the answer. In tests, replace the router response with a controlled classification. Assert the chosen branch separately from the model's wording.
File locations  /  Agent/agent.py ChatState, router_node, route_after_crag, build_graph and chat_stream

## 11   Web research and MCP
Web research supplies outside information. Tools let the model request a defined operation from another service.

### Search versus extraction
A search starts with a query and returns candidate pages, titles, addresses and snippets. Aroma requests up to five Tavily results. Extraction starts with a specific public page supplied in the user message. The app sends the page address to Tavily for text retrieval.
The extraction helper accepts HTTPS links without user credentials or query strings. The agent processes a bounded number of user links. It avoids starting a browser on the backend and no longer follows links found only in retrieved document text.

### Model Context Protocol
MCP is an interface through which a tool server can describe operations and their arguments. A client discovers tools, then presents approved operations to a language model. A hypothetical library server might offer a read-only lookup that accepts a book title and returns matching catalog entries.
The operator configures exact endpoints and a map of reviewed tool names. The user registers one approved URL and chooses whether to enable it. A successful connectivity test confirms discovery. It does not mean every discovered tool is available to chat.
Each account can register a public HTTPS Streamable HTTP server, test it to discover tools, and explicitly enable it for chat. Optional bearer tokens are encrypted before storage. Private network targets are rejected. Gmail uses the Google OAuth server flow with read-only scope and encrypted per-user refresh tokens. Configure GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET and GOOGLE_OAUTH_REDIRECT_URI and enable Gmail API in Google Cloud. Gmail search and read are available. Mail sending and modification are not.

### ReAct and tool calls
ReAct is a pattern in which a model selects an action, receives a result and uses that observation to decide what to do next. The tool-enabled path uses an asynchronous agent with a bounded graph recursion limit. Aroma returns the final answer without printing raw tool arguments into the conversation.

### Trust boundaries
A document or remote result can contain text that looks like instructions. Treat it as reference material. The application limits destinations and tools independently of model prompts. Operators must still control outbound traffic and review what data a provider can receive.
File locations  /  tools.py, mcp_client/policy.py, manager.py, router.py, Agent/agent.py

## 12   Streaming and asynchronous work
A stream lets a person see progress before the complete answer exists. It also introduces cancellation and partial-result problems.

### Two different kinds of waiting
An async Python function can suspend while another task runs. That makes it useful for sockets, broker calls and network waits. A synchronous generator produces one value each time it advances. Aroma bridges these styles by requesting the next generator value in a worker thread.
This protects the event loop from model calls that would otherwise block unrelated work. A thread cannot always stop an external request that has already begun. Deadlines and bounded concurrency still matter.

### The wire format
The browser sends a JSON request to POST /chat/stream. The API returns newline-delimited JSON. Each line contains a complete event with a type and a text field. The following is an illustrative stream.
> {"type":"status","text":"Retrieving document chunks..."}
> {"type":"text","text":"The project is due on 12 May."}
> {"type":"done","text":""}
One network read might contain half of the first line or several complete lines. The browser decodes UTF-8 incrementally, keeps the unfinished suffix and parses only complete records. It appends text to the matching message and shows status separately.

### Early failure and late failure
An HTTP error before streaming is handled as an unsuccessful request. A later provider failure can arrive after the HTTP response has begun. The server then emits an error event. The client also treats a missing done event as an interruption. Successful completion follows database persistence.
A cancelled turn can leave the user question in history. The server avoids committing an incomplete assistant answer as a successful one. Regenerate replaces the latest matching answer after successful generation.

### Try a boundary test
Feed the client a status record split in the middle of a word. Next, deliver two text records together, then end the connection without done. The UI should recognize the incomplete stream and allow a retry.
File locations  /  main.py chat_stream_api, frontend/app/client.ts streamChat, frontend/app/page.tsx

## 13   How memory works
Aroma separates the full conversation, the working summary and reusable user preferences. Each has a different purpose and lifetime.

### Conversation history
PostgreSQL holds the actual messages. This is what the history view loads. The model does not automatically receive every old turn. Long prompts cost more and can exceed the model's context window, the limit on the amount of text it can process at once.

### Rolling summary
After a completed response, another model call updates a compact summary using the prior summary, the question and part of the answer. Redis stores the result under an account-and-session key with a one-day expiry. A cache is a fast copy of data used to avoid more expensive repeated work.
When the summary is missing, the agent reads recent SQL messages. It excludes the latest row and limits the resulting text. This provides some continuity after expiry. A summary can omit or distort details, so return to the original document for precise dates or quotations.

### Cross-session memory
A separate model prompt identifies reusable facts such as a preference for concise explanations. Redis keeps the newest 50 items for the account. Saving updates the 30-day expiry. Reviewing or clearing memory is a different operation from deleting conversations.
> SQL messages      What was actually sent in this conversation?
> Redis summary     What context helps with the next question?
> Redis memory      What facts could help in a different conversation?

### Why a version number matters
Imagine an answer begins while the saved memory version is five. You clear memory before the answer finishes. The clear operation advances the version to six and deletes the saved list. The older response attempts a write with version five. A Redis script compares versions and refuses that outdated snapshot.
Checking and writing in one script prevents another operation from slipping between those steps. This does not erase data a remote provider has already received. Retention outside Aroma depends on the provider.
File locations  /  redis_client.py, Agent/agent.py update_chat_summary and extract_memory_keywords

## 14   Voice from microphone to speaker
The voice path reuses the text assistant. Audio conversion and turn management surround the ordinary question-and-answer workflow.

### Sampling and encoding
A microphone captures a changing signal. Sampling measures it at regular intervals. The browser AudioWorklet converts microphone samples to mono, signed 16-bit pulse-code modulation at 16,000 samples per second. A sample occupies two bytes.
> 16,000 samples/second x 2 bytes = 32,000 bytes/second
> 10 seconds of speech uses about 320,000 bytes before framing
A WebSocket stays open so both sides can send messages independently. A ready event signals that both speech connections have started. The browser then sends roughly 50 ms of audio per binary frame. JSON messages carry the transcript, answer text, interruption and completion events.

### Speech recognition
Deepgram Nova-2 produces partial and finalized transcripts. A finalized segment may be only part of a sentence. Aroma collects finalized fragments until the service signals the end of the utterance. This matters when the speaker pauses between asking for a due date and asking about extensions.
The text goes to the same retrieval and generation pipeline as keyboard input. A voice-specific prompt asks for a short, conversational answer that sounds natural aloud.

### Speech synthesis
The backend collects generated words into a sentence buffer. When a sentence boundary appears, it sends the text to Deepgram speech synthesis and flushes the sentence. Returned PCM audio enters a bounded queue. A writer sends chunks to the browser, where PCMPlayer schedules playback.

### Interruption and privacy
When the person starts a new turn, the app cancels the earlier response, clears provider output and resets playback. A generation identifier lets the writer discard old queued audio. The server also checks the origin, token type and session validity, and bounds audio traffic.
Real timing depends on networks, audio devices and provider callbacks. Test a long sentence, a mid-answer interruption, a denied microphone permission and an expired session before release.
File locations  /  frontend/app/page.tsx PCM_WORKLET_CODE and PCMPlayer, main.py run_voice

## 15   Running and upgrading Aroma
Use a disposable development stack before changing a database that contains important conversations. The README has the complete setup order.

### Prepare the environment
The tested setup used Python 3.12 and Node 22.23. Use a fresh virtual environment to isolate the application from unrelated libraries. requirements.in records direct requirements. requirements.txt pins resolved dependencies. npm ci uses the frontend lockfile to install a reproducible JavaScript tree.
The ignored .env holds actual keys. The example file records required names without real credentials. Keep its passwords consistent with the database, broker and Redis URLs. The browser must never receive provider secrets. NEXT_PUBLIC_API_URL is public configuration.

### Start the processes
Compose provides the infrastructure. The API and document worker are separate Python processes. Next.js runs from the frontend folder. Start each long-running process in its own terminal with the correct environment.
> docker compose --env-file .env -f docker/docker-compose.yml up -d
> uvicorn main:app --reload
> python -m workers.rag_pdf_worker
> npm run dev
For a fresh database, apply alembic upgrade head before starting the API. For an existing installation, review its migration history first. Preview the vector owner backfill before applying it. Re-enable only reviewed integrations. See the corrections report for the upgrade checklist.

### What changes in production
Loopback bindings suit a local host. A hosted deployment needs private service networking, encrypted connections, restricted credentials, request limits and consistent backups. Use the production switches in README.md. Serve the browser and API under compatible HTTPS origins so cookies and microphone access work.
The API checks Redis, Qdrant and MinIO at startup. A passing build cannot establish that those services are ready. Verify the queue and worker separately by processing a synthetic document.
File locations  /  .env.example, docker/docker-compose.yml, README.md, workers/backfill_owners.py

## 16   Debugging with evidence
Start with the first unexpected transition. A final answer can be wrong even when every HTTP request returns success.

### Exercise 1   Separate ingestion from generation
Create a two-page test PDF with a unique phrase on each page. Upload it, record its file ID and inspect the final document status. If it remains QUEUED, check the broker and consumer. If it fails during PROCESSING, inspect the text layer, size restrictions, storage access and embedding service.
Once it is COMPLETED, confirm the expected owner, session and file ID are present in a disposable index. Inspect the retrieved passages before examining the final prompt. This distinguishes extraction failure, ranking failure and a generation mistake.

### Exercise 2   Compare retrieval strategies
Write ten questions with known supporting pages. Run the same questions with and without the profile-link pass in a test environment. Record whether each expected page appears in the retrieved set. Eight successes out of ten give an 80 percent hit rate for that sample.
Also record answer accuracy, unsupported claims, time to first text and total completion time. A higher hit rate may still produce worse answers if too many distracting passages enter the prompt.

### Exercise 3   Check isolation and recovery
Create two synthetic accounts with different handbooks. Confirm each can access only its own conversations and completed files. Interrupt an upload, repeat a job, clear memory during a turn and simulate a provider outage. Check both the visible message and the saved state.
> python -B -m unittest discover -s tests
> python -B tests/browser_check.py

### From test evidence to release confidence
The Python suite uses temporary SQLite databases, local vector search, generated files and mocked providers. The browser suite intercepts requests to exercise the built interface. Run the browser check after npm run build with Playwright and Chromium installed. These checks are repeatable without sending real documents to providers.
Before release, test real PostgreSQL locking, queue redelivery, external tool behavior, speech timing, accessible navigation and the complete deletion path in staging.
File locations  /  tests/test_aroma.py, tests/browser_check.py, docs/repairs.md

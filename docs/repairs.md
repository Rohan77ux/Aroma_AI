# Corrections and verification

## What changed in Aroma
The application now builds and passes the local regression suite. Live AI checks passed on the isolated stack. The hosted upgrade and device checks remain open. See Aroma-Verification.pdf.

### How to read this record
This report follows the 35 findings in Aroma-Audit-and-Repair-Guide.pdf. It describes the revised working tree, including local edits present before the repair. The original audit remains a dated baseline. Use the PDF bookmarks to move between topics.
A local test used disposable data or simulated providers. A code change means the implementation was inspected but some behavior still needs the real environment. No customer data, deployed service or live account was modified by the tests.

### What passed
All 15 backend tests passed in a fresh Python 3.12 environment. The frontend passed ESLint, TypeScript and its production build. Chromium checked the built page at four widths. Compose configuration validation also passed.
The updated npm scan and the scan of 123 locked Python distributions reported zero known advisories at the time of review. The old environment contained extra packages. The earlier advisory CSV remains a historical record.

### Changes people will notice
Sign in again after the signing key changes. Old integrations need review before they are enabled. The picker accepts PDF, TXT and DOCX. Clearing history now asks for confirmation and removes uploaded documents too. Saved memory has its own control.

### Before public use
Read page 7 before starting the upgraded stack. Do not point a new build at an existing database without a backup and a migration plan. Hosted database metadata was checked read-only. All writes used disposable local stores.
File references use repository-relative paths. Edit docs/repairs.md and rerun python docs/render.py to publish a later revision.

## Identity and account separation
The main change is that the authenticated account now determines which records and tools a request can use.

### Login and password handling
Previously, a mixed-case email could be stored in lowercase and fail on the next login. Signup and lookup now normalize the address consistently. A concurrent duplicate registration rolls back. New passwords need at least ten characters. The server checks the 72-byte bcrypt limit before hashing. A validation error leaves submitted secrets out of the response.
Local tests covered mixed-case login, duplicate signup, long multibyte passwords and validation redaction.
File locations  /  crud/user.py, main.py, frontend/app/auth.tsx

### Token signing, refresh and logout
The fixed signing fallback was removed. A random JWT key was added to the ignored local environment. Production configuration requires secure cookies and an HTTPS frontend. Access lasts up to 15 minutes. Refresh uses a one-time identifier and retains the original one-hour or seven-day deadline. Logout revokes the session family.
The browser now attempts refresh when restoring a session after expiry. It shares one in-flight refresh within a page. Redis lookup failures return a service error. Tests exercised rotation, rejection of spent tokens, logout and a simulated Redis outage. Test simultaneous tabs and Redis recovery in staging.
File locations  /  security.py, redis_client.py, frontend/app/client.ts

### Switching accounts and sessions
The old component could retain a draft, attachment, microphone or request when a different user signed in. The authenticated workspace now unmounts on sign-out. Switching chats cancels generation, releases resources and invalidates stale callbacks. Failure to confirm server logout produces a warning.
Local tests confirmed cross-account message denial. Verify the microphone indicator and account switching during a real recording on a shared device.
File locations  /  frontend/app/page.tsx, crud/session.py

### Usage limits
The API applies fixed-window limits to registration, sign-in, refresh, password checks, uploads, chat and voice. Per-process slots bound simultaneous text and voice work. A test forced the sign-in threshold and received HTTP 429. Deployment-wide limits still need a gateway and load testing.
File locations  /  security.py, main.py

## Integrations and private data
The most restrictive changes affect MCP connections and the way external content enters the assistant.

### Account-owned MCP settings
The previous routes trusted a caller-supplied user ID. Every operation now depends on the signed-in account. The API no longer returns headers, process settings or environment values. The shared demo account is no longer the default. The tests covered anonymous requests, two separate accounts, a forged user selector and forbidden settings.
File locations  /  mcp_client/router.py, schemas.py, crud.py

### Approved tools only
Hosted users can register exact, operator-approved HTTPS endpoints. The backend rejects process transports, arbitrary headers and unapproved destinations. It skips the unused cache and discovers tools per request. Only tool names approved for the matching endpoint can enter chat. The user also enables the server.
The migration disables existing integrations without dropping their records. Review sensitive legacy fields and rotate reused secrets. A mocked discovery test confirmed filtering. Read-only behavior depends on the operator verifying the remote service. Real MCP interoperability still needs staging.
File locations  /  mcp_client/policy.py, manager.py, models.py, frontend/app/integrations.tsx

### Web access and logs
The service no longer opens a browser or directly fetches arbitrary pages. Tavily handles extraction of explicit user links. Links found only inside a document no longer trigger automatic page extraction. Search can still receive a model-generated query based on context. Review provider data handling before using confidential documents.
Raw tool arguments are no longer streamed into replies. Broker URLs, search queries and voice transcripts were removed from the affected application logs. Provider libraries and infrastructure still require log review.
File locations  /  tools.py, Agent/agent.py, rag_rabbitmq/producer.py, workers/rag_pdf_worker.py

### Infrastructure
Compose binds published ports to loopback, requires credentials for Redis and Qdrant and enables Redis append-only persistence. Alembic reads the application database URL. Production checks require encrypted connections for object storage, Redis and Qdrant. Compose syntax passed. Host reachability, certificates and deployed credentials were not tested.
File locations  /  docker/docker-compose.yml, alembic/env.py, storage.py, minio_client.py

## Uploads and retrieval
A request for a document answer now waits for all selected files to finish processing successfully.

### File selection and failure handling
Images were advertised without server support. The picker, drop zone and server now accept PDF, DOCX and UTF-8 TXT. The interface limits batches to five files and 30 MB total. Each file is limited to 10 MB and plain text to 1 MB. The API limits the full multipart body to 32 MiB. Status polling stops on errors, cancellation or timeout.
The server checks signatures, archive size and document structure. Parsing runs in a child process with time, page, character and chunk limits. Isolated tests exercised invalid files, text splitting and extraction from a generated PDF. Scans without a text layer need OCR before upload.
File locations  /  ingestion.py, rag_services.py, frontend/app/client.ts

### Queue state and retries
Previously a failed publish could be reported as queued. The API now records the actual result and uses a conditional update to avoid overwriting a faster worker. The worker reads its object key from SQL, checks the digest and retries indexing up to three times. It rejects malformed jobs and records terminal failures.
A recovery loop checks for older UPLOADED rows. The partial unique index and session lock reduce duplicate work. Retries use stable vector IDs. Tests simulated broker failure, normal completion, malformed input and a delayed dispatch. A separate dead-letter service and full crash testing remain operational work.
File locations  /  workers/rag_pdf_worker.py, workers/index_document.py, models/document.py

### Retrieval boundaries and old documents
The API verifies the conversation owner and limits the search to completed file IDs. Qdrant also checks the owner and session on each vector. Missing identity or an empty result stops document generation. A local Qdrant test returned only the authorized entry from four candidates.
Legacy vectors lack the new owner field. The backfill matches file ID, session and digest against SQL before adding an owner. Its preview and repeat run passed on synthetic records. The handbook test exercised real graph routing and grading with simulated model replies. Apply it to real data only after review. Mismatched or incomplete records need investigation.
File locations  /  Agent/agent.py, workers/backfill_owners.py, storage.py

## Chat, memory and voice
Changes separate server errors from answers and make the visible history agree more closely with stored messages.

### Chat streaming
A blocked request used to appear as a reply. The client now checks the HTTP result and buffers complete newline-delimited JSON records. Progress, content, error and completion are separate events. The API saves a completed reply before sending done. A failed stream leaves the submitted question in SQL and does not persist the partial answer.
Both the API test and the browser test exercised failures. Third-party clients expecting raw text must update their parser.
File locations  /  main.py, frontend/app/client.ts

### History, regeneration and deletion
Loading a long chat starts with the latest 50 messages. The new earlier-message control uses a cursor. Regeneration updates the latest matching reply without inserting another question. Previous answer versions are not retained. A 55-message test confirmed both pages. Another test regenerated a reply without duplicating the prompt.
Clear history now calls an owner-scoped deletion route after confirmation. It checks for active uploads and clears message rows, uploaded objects, vectors and cached chat state. Browser tests confirmed the deletion request. Because the stores do not share a transaction, partial failures require retry and reconciliation.
File locations  /  crud/message.py, main.py, frontend/app/page.tsx

### Saved memory
The interface offers a separate memory review and clear action. A version check stops an older response from restoring a cleared snapshot. Up to 50 items are retained for 30 days after the last write. Legacy keys without expiry gain one when read. Clearing memory leaves chat history intact. Exercise the Lua write and deletion race on a staging Redis instance.
File locations  /  redis_client.py, Agent/agent.py

### Voice
The WebSocket checks the access cookie, origin, ownership and revocation. It periodically revalidates the session. Finalized transcript parts accumulate until the utterance ends. Interruption clears speech output and marks old audio as stale. The browser releases the microphone when stopped. Tests rejected an untrusted origin and the wrong token type. A simulated call joined two transcript segments and reached speech synthesis. Live Deepgram and browser playback passed with generated input. Physical devices remain unverified.
File locations  /  main.py, frontend/app/page.tsx

## Interface and build quality
The browser tests exercised the production bundle with synthetic account data and intercepted API responses.

### Responsive navigation
The only history panel used to disappear below wide desktop sizes. The smaller layout now includes history and search in the navigation drawer or sidebar, alongside New chat. History refreshes after a turn. Chromium confirmed access to history and search at 390, 768, 1200 and 1440 pixels. Real touch interaction still needs a device check.
File locations  /  frontend/app/page.tsx, tests/browser_check.py

### Buttons, forms and keyboard use
The unused notification bell and unfinished navigation entries were removed. The composer accepts multiple lines. Enter sends, Shift+Enter inserts a newline and composing text with an input method does not submit prematurely. Login fields have linked labels. Icon actions have names and the integrations dialog uses native modal behavior.
Chromium checked field names, visible button names, dialog opening and Escape. Darker supporting text, stronger button colors, keyboard outlines and reduced-motion styles improve readability. A full screen reader and contrast review remains open.
File locations  /  frontend/app/auth.tsx, integrations.tsx, globals.css

### Dependency and build repairs
The old Python environment lacked six declared packages. The revised manifest lists what the running application uses. The lock includes its transitive dependencies. A fresh installation loaded the API and passed the tests. The PostgreSQL URL selects the installed psycopg2 driver explicitly.
The frontend uses updated packages, a patched CSS parser and locally bundled Geist fonts. Turbopack could not bind its compiler port here. Webpack successfully built the same application. ESLint went from 26 errors and 5 warnings to a clean run.
File locations  /  requirements.in, requirements.txt, frontend/package.json, package-lock.json

### Interpreting the dependency scans
The original npm scan reported 11 production findings. The original Python scan reported 295 matches across the entire installed environment. New results concern the revised npm tree and Python application lock. Extra packages left in an older environment do not inherit the clean lock result. Use a fresh environment for deployment.

## Rollout and remaining checks
These steps describe the upgrade. They were not applied to a live database, provider, queue or customer index.

### 1   Preserve data and review configuration
Back up PostgreSQL, Redis, MinIO and Qdrant. Record the current release and volume names. The local ignored environment now includes a generated signing key and Redis and Qdrant settings. Recreate the affected services with matching credentials. A running old Redis service may reject the new password until this is done. Rotate previously exposed database, broker and storage credentials at their source.
> docker compose --env-file .env -f docker/docker-compose.yml config -q

### 2   Test the schema and vector upgrade
On an isolated copy, pause writers, review duplicate pending uploads and check the database's Alembic revision. Existing tables created outside Alembic require reconciliation. The integration migration disables legacy entries for review. Preview the count, confirm ownership, then run the backfill with the additional --apply option.
> alembic upgrade head
> python -m workers.backfill_owners

### 3   Repeat the checks
Use the activated backend environment from the repository root. Run the npm commands from frontend. The browser check uses Playwright with Chromium installed separately. See README.md for the setup order.
> python -B -m unittest discover -s tests
> npm run lint && npm run build
> python -B tests/browser_check.py

### 4   Release only after staging
Verify a real upload through RabbitMQ and MinIO, a cited answer, voice interruption, logout during a call, simultaneous refreshes, approved MCP tools and deletion across all stores. Check screen readers, a physical phone and realistic load. If any data boundary fails, stop the rollout and restore a consistent snapshot before retrying.

## Follow-up corrections from live tests
Aroma-Verification.pdf records the live scenarios and outcomes. These changes address the issues observed or checked during that run.

### Starting a call
Chromium previously sent audio before the server finished opening both Deepgram connections. The browser now waits for a ready message and sends groups of about 800 samples at 16 kHz. Deploy the matching browser and API together. The updated voice test checks the ready message before sending speech.
File locations  /  frontend/app/page.tsx, main.py, tests/test_aroma.py

### Temporary database loss
A database operational error now produces a retryable HTTP 503 response without connection details. Stopping and restarting the disposable PostgreSQL service confirmed both the response and recovery.
File locations  /  main.py, tests/live/recovery.py

### Preferences and tools
Memory extraction now explicitly includes requested personal preferences. A repeat test saved and recalled a favorite color and confirmed that the clear action removed it. The first inconsistent result still warrants monitoring.
A private HTTPS tool server can use an operator-provided PEM trust bundle through MCP_CA_FILE. Without it, the normal trusted certificates apply. The URL and tool approval rules still apply.
File locations  /  Agent/agent.py, mcp_client/policy.py, .env.example

### Hosted release
Read-only inspection confirmed that Neon is one revision behind. The pending migration disables existing integrations and adds a unique index. Rehearse the upgrade with a restored copy before writing to the hosted database. Physical sound and the deployed site still need confirmation.

## User connected tools and Gmail OAuth
Users can add public HTTPS Streamable HTTP MCP servers, inspect discovered tools and explicitly enable servers for chat. Optional bearer tokens are encrypted at rest using a key derived from JWT_SECRET. Requests reject local and private resolved addresses. Enabled MCP tools can take actions exposed by their server, so users should review provider permissions before enabling them.

Gmail uses Google OAuth with PKCE-free server-side authorization code flow, offline access and the Gmail read-only scope. Refresh tokens are encrypted in the new oauth_credentials table. Connected users receive Gmail search and read tools. Sending and modifying mail are not enabled. Google OAuth credentials and the callback URL must be configured by the site operator. The local project has no Google client credentials, so live consent and mailbox access were not tested.

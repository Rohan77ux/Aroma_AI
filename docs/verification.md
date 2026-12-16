# End-to-end verification

## What passed and what remains
Aroma completed a live chat, a cited document answer and a spoken exchange. The hosted database still needs a reviewed upgrade before deployment.

### Scope of this run
A production build of Next.js ran locally with FastAPI and a real ingestion worker. PostgreSQL, Redis, RabbitMQ, MinIO and Qdrant used isolated Docker volumes. Test accounts, a fictional handbook and generated speech kept personal files and recordings out of the tests.
OpenAI, Tavily and Deepgram received live test requests. A local HTTPS server exercised MCP. A separate read-only query checked the hosted Neon database.

### Release decision   /   Hold the hosted upgrade
Neon reported revision 860a60d45746. This checkout expects 91a23bf721cb. All six expected tables were present. The revision gap matters because the pending migration disables existing integrations and adds a unique index for active uploads. No hosted migration was applied.

### How to read the results
A pass means the stated outcome was observed for the tested input and environment. A retest records an earlier issue. Physical audio, an external MCP server and production traffic remain open. The last page explains how to close those gaps.
The test processes stopped and the temporary Docker volumes were removed. The test code remains under tests/live for another isolated run.

## Sign-in, reliability and browser
The checks followed two independent accounts through authentication, parallel work and recovery after a service interruption.

### PASS   /   Account lifecycle
Signup created authenticated sessions. Logout rejected the former access token. Signing in again restored the two messages from the document conversation. Removing the access cookie triggered a successful browser refresh.
A separate test shortened the lifetime of a signed test token. The API accepted it before expiry and returned 401 after expiry. Refresh restored access. Two simultaneous uses of the same refresh cookie produced one success and one rejection.

### PASS   /   Concurrent requests and ownership
Eight threads ran 16 paired identity and history checks across two accounts. Each returned the expected user and empty initial history. During document processing, the second account received 403 for the first account's document status, messages and upload destination.
These checks cover a small concurrency sample. They do not measure maximum capacity or latency under sustained demand.

### PASS   /   Offline browser and database outage
Chromium went offline during submission. The app displayed a warning and restored the draft. One early check read the field too soon. The test now waits for the restored value. After reconnecting, the same browser completed a voice call.
Stopping only the test PostgreSQL container caused the sessions route to return 503 with a retry message. After restart, both accounts could use the API without restarting FastAPI.

### PASS   /   Regression checks
The backend passed 15 tests. ESLint and the production build with TypeScript passed. A separate browser suite with intercepted responses checked history and search at 390, 768, 1200 and 1440 pixels, a failed send followed by retry, the integration dialog and clearing history.

## Documents, answers and memory
The document test checked the original file, the searchable vectors and the generated answer so that a plausible reply alone could not pass the test.

### PASS   /   Upload and indexing
The browser API accepted course.pdf for processing. The worker consumed the queued job and marked it complete with two chunks. MinIO contained one original object. A Qdrant count filtered by the file identifier returned two vectors. A duplicate upload returned the same identifier.
An unsupported PNG was rejected. An intentionally broken PDF reached FAILED. The valid document remained usable.

### PASS   /   Answer and citations
Aroma reported document retrieval, relevance evaluation and answer generation. The question asked for the capstone deadline and the group responsible for extensions. Both facts and both page references matched the source.
> course.pdf  /  page 1     19 April 2031
> course.pdf  /  page 2     Written approval by the Amber Panel

### RETEST PASSED   /   Saved preferences
A first run answered lavender but did not return the preference from saved memory. A repeat succeeded before the prompt changed, so the original cause remains uncertain. The extraction prompt now calls out explicitly requested preferences.
The next run saved lavender, recalled it in a new chat and returned a count of zero after clearing memory. Model-based extraction can still omit a fact. Repeat across languages and preference types before promising reliable recall.

### PASS   /   Deleting a conversation history
After clearing the first account's history, its session list was empty. The object count and filtered vector count both fell to zero. The second account retained its original two-message conversation.

## Live AI, voice and tools
The tests used real provider connections. The microphone signal came from a generated recording of a short question.

### PASS   /   OpenAI and Tavily
GPT-4.1 mini returned the requested word BLUE. The text-embedding-3-small model produced 1,536 values. Tavily returned a python.org source. The app also entered its web search route and named the correct domain.

### RETEST PASSED   /   Speech and browser playback
Deepgram generated a recording asking for the capital of France and recognized the question on transcription. In early browser runs, audio frames left Chromium but no transcript arrived. The server now signals readiness after both speech connections start. The browser waits for that signal and groups samples into roughly 50 ms frames.
The recording also gained a longer lead-in. Two subsequent browser runs received the question, displayed Paris and completed a non-silent Web Audio buffer. Several timing changes were made together. The test cannot isolate a single cause or confirm what a listener hears.

### PASS   /   Interruption and logout
A WebSocket test cancelled a turn after transcription, received cancellation and asked again. The next answer contained Paris and returned audio. Logging out during the open call closed it with code 1008. This test used a cancellation message. A person speaking over playback still needs to test the experience.

### PASS WITH LOCAL SERVER   /   MCP
An isolated HTTPS tool server exposed two tools. Discovery succeeded. The enabled lookup tool supplied a fresh random catalog code that the assistant returned exactly. The excluded fixture tool did not run. A dedicated test certificate kept TLS verification enabled. This result covers the local integration path only.

## How to finish release verification
Keep a separate result for each deployment and device. Record the build, environment, time, expected result and actual result without storing private content.

### 1   Rehearse the hosted migration
Restore a recent backup to an isolated staging database. Check for duplicate active uploads by session and file hash. Review enabled integrations with their owners. Apply the migration there and confirm revision 91a23bf721cb and the pending-upload index. Re-enable reviewed integrations and verify existing accounts and files. Rehearse restoration before scheduling the hosted change.

### 2   Test a microphone and speakers
On the intended phone and computer, grant microphone access and ask a question after recording starts. Confirm the transcript, audible answer and absence of echo. Interrupt the reply, ask another question and check that old speech stops. Deny access once and verify the recovery message. End the call and check the device's microphone indicator.

### 3   Test the deployed service and real integration
Use a test account on the intended HTTPS site. Confirm cookie refresh, voice through the proxy, file upload, worker completion, cited answer and deletion. Use an approved external MCP endpoint and compare a known read-only result with the assistant's answer. No deployment URL or approved third-party tool server was available for this run.

### 4   Measure operational limits
In staging, repeat with representative concurrent users, larger documents, provider timeouts and interrupted worker jobs. Record error rates and response times. Check monitoring, queue recovery and backup restoration. Use screen readers and real mobile devices for final accessibility checks.
File references  /  tests/live, tests/test_aroma.py, tests/browser_check.py

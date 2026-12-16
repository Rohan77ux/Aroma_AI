# Repeating the isolated checks

These opt-in scripts use real provider credits. Run them from the repository root on macOS with Docker, Node 22 on PATH, a built frontend, the Python environment, Chromium for Playwright, ffmpeg, PyYAML and OpenSSL 3. The provider probe reads the project .env and checks the hosted PostgreSQL schema read-only. The application uses disposable local storage. Leave all test ports free, including 3000 and 8000. Run Python with assertions enabled.

Use one shell for setup and requests. The variable RUN points to a new private directory with temporary credentials. Keep it private. Review probe output for successful provider calls before continuing.

```sh
source .venv/bin/activate
RUN="$(python -B tests/live/setup.py)"
docker compose --project-directory "$RUN" up -d --pull never
python -B tests/live/probes.py "$RUN"
ffmpeg -loglevel error -i "$RUN/question.wav" -af "adelay=8000:all=1,apad=pad_dur=50" -ar 48000 -ac 1 "$RUN/voice.wav"
openssl req -x509 -newkey rsa:2048 -noenc -keyout "$RUN/key.pem" -out "$RUN/cert.pem" -days 1 -subj '/CN=localhost' -addext 'subjectAltName=IP:127.0.0.1'
python -B tests/live/stack.py "$RUN" &
STACK_PID=$!
```

Wait for startup in api.log, fixture.log, worker.log and frontend.log inside RUN. The stack supervisor stops its own processes after 25 minutes. Run recovery last because it briefly stops the test database. Signup is limited to eight requests per minute. Wait for the next minute if a retry hits that limit.

```sh
python -B tests/live/journey.py "$RUN"
python -B tests/live/browser.py "$RUN"
python -B tests/live/integration.py "$RUN"
python -B tests/live/voice.py "$RUN"
python -B tests/live/recovery.py "$RUN"
```

Stop the supervisor and remove the isolated containers and volumes even if a check fails. Confirm RUN is the temporary directory created above before cleanup. Delete that directory after reviewing the results. It contains secrets.

```sh
touch "$RUN/stop"
wait "$STACK_PID"
docker compose --project-directory "$RUN" -p "$(basename "$RUN")" down --volumes
```

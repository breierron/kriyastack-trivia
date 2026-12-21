# kriyastack-trivia

A browser-based trivia game about laboratory science and computer engineering.
The trivia project owns the game and uses Kriya Stack's engineering workflow.

See the [Trivia Game high-level technical design and delivery roadmap](docs/trivia-game-hltd.md)
for the local-first design and the staged path to Google Cloud.

## Play locally

![KARMA कर्म — Karma, lemma karman. Dictionary gloss: action, work, deed, function, duty, practice. A light Wiki and document header using the Karma role icon; project metaphor: ascending steps for approved implementation.](https://raw.githubusercontent.com/breierron/kriyastack/main/assets/headers/karma-wiki-light.svg)

Use Python 3.11 or later in an active virtual environment. From a clean
checkout, follow [#9's authorized seed-bank handoff](docs/local-seed-bank.md)
to obtain the exact reviewed bank from the owner and place it at the ignored
`data/questions.parquet` path. Do not copy it into `browser/` or commit it.

From the repository root:

```shell
python -m pip install -r requirements.txt
python -m trivia
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The launcher serves the
GUI and same-origin round API in one loopback process. The default bank path
is relative to the repository root, not the shell's working directory. No
cloud setup or credentials are required. Stop the process with Ctrl+C;
in-progress rounds are not saved.

- `--port 8001` uses a different available loopback port.
- `--bank-path path/to/questions.parquet` uses another authorized local file.
  An override can be absolute or relative to the shell's working directory.
  If the bank is missing or invalid, the GUI still loads, but a round cannot
  start.

For example, `python -m trivia --port 8001 --bank-path data/questions.parquet`
serves the GUI at `http://127.0.0.1:8001`.

The local GUI uses [Field Notebook](https://github.com/breierron/kriyastack-trivia/issues/25#issuecomment-7823618965):
the lab-and-computing illustration sits beside the game on desktop and
below the controls on phones. Progress and the final score are given in
text as well as shown graphically.

### Real-browser validation

With the authorized bank in place, an active virtual environment, a free
port 8000, and a machine that supports Playwright's Chromium (including its
system browser dependencies), run from the repository root:

```shell
python -m pip install -r requirements-browser-test.txt
python -m playwright install chromium
python -B -m unittest discover -s tests/integration -v
```

The opt-in suite starts and stops its own loopback servers and uses fresh
headless Chromium contexts. It plays and replays all three difficulties,
drops a response after the real API accepts an answer, and restarts the
process to verify lost-round recovery. It also checks both overrides, GUI
asset boundaries, API response fields, browser storage, and the Field
Notebook layout, keyboard focus, and touch targets. Use an isolated
checkout with a synthetic bank and player name for publishable screenshots;
do not publish traces, screenshots, responses, or other data from the
owner-reviewed bank or from real players.

> **Revision (2026-12-17):** Karma — implementation; authenticated account
> `@breierron`. [#12](https://github.com/breierron/kriyastack-trivia/issues/12)
> adds a supported launch and validation path to the component handoffs below.
> The launcher composes the existing modules, allowlists only the three GUI
> files, and leaves round state with the API. Sources: #9–#12 and
> [HLTD §5](docs/trivia-game-hltd.md#5-startup-cloud-operation-and-safeguards).
> Status: local guidance only; the seed still requires owner authorization,
> no hosted behavior was tested, and Mānava retains approval, publication, and
> merge authority.

## Play through the private Cloud Run proxy (owner only)

![KARMA कर्म — Karma, lemma karman. Dictionary gloss: action, work, deed, function, duty, practice. A light Wiki and document header using the Karma role icon; project metaphor: ascending steps for approved implementation.](https://raw.githubusercontent.com/breierron/kriyastack/main/assets/headers/karma-wiki-light.svg)

For a backend-only curl demo and test checklist, see the
[private game API walkthrough](docs/game-api-flow.md).

This optional mode does not change `python -m trivia` or use a local question
bank. After the private service is deployed, follow Google's
[Cloud Run proxy prerequisites](https://docs.cloud.google.com/run/docs/authenticating/developers).
Use a supported Google Cloud CLI environment with the authorized owner account
active and permitted to invoke the intended service. Run the CLI proxy and
Python on the same host/network environment (for example, both inside WSL) so
they share IPv4 loopback. In separate terminals, start the reviewed service
proxy and then the GUI from the repository root:

```shell
gcloud run services proxy lab-and-logic --project lab-and-logic-dev --region us-central1 --port 8080
python -m trivia --cloud-relay
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000), not `localhost`. If needed,
use `--port` for a different GUI port and open that exact address; the upstream
remains `127.0.0.1:8080`. Do not start the GUI against an unknown process on
that port. Do not pass a token to the launcher or put credentials into the GUI.
The Cloud CLI supplies the active account's identity credential after the
relay, not from the browser. Stop both processes with Ctrl+C when finished.
Loopback limits network exposure; it does not authenticate other local
processes. Use it on a trusted workstation.

The relay forwards only the existing round methods and paths, checks the
expected Host and any supplied Origin, and requires the same Origin for writes.
Ordinary same-origin reads may omit Origin. The relay does not enable CORS,
follow redirects, forward browser cookies or authorization, or pass upstream
response headers to the GUI. It caps request bodies at 16 KiB and upstream
responses at 1 MiB and sets a five-second upstream socket timeout.
Python access logs are off. Do not enable request/response tracing or publish
proxy diagnostics containing game data or credentials.

The offline suite uses a stand-in and does not sign in or call Google. To play
one round through both real loopback listeners with Chromium, install
`requirements-test.txt`, `requirements-browser-test.txt` and Chromium as above,
leave port 8080 free, and run the following with
`TRIVIA_TEST_RELAY_BROWSER=1` set in the shell:

```shell
python -B -m unittest discover -s tests -p test_local_relay.py -k RelayBrowserTest -v
```

[#23](https://github.com/breierron/kriyastack-trivia/issues/23) owns live
validation: verify the CLI is listening on IPv4 loopback, sign in as the owner
and complete a round, verify non-owner invocation is denied, then start a new
round after the installed CLI's token renewal cycle and check recovery if sign-in
expires. Record only status and timing summaries, and check that logs do not
contain round IDs, bodies, names, choices, or credentials. If the preferred
proxy does not work in the supported environment, bring the evidence and
options back to Mānava rather than adding authentication infrastructure.

> **Revision (2026-12-17):** Karma — implementation; authenticated account
> `@breierron`. [Approved #22](https://github.com/breierron/kriyastack-trivia/issues/22)
> adds a separate launcher option while retaining the local-first default.
> The same GUI uses the existing API contract; a fixed proxy and explicit
> round routes make the forwarding boundary reviewable.
> Sources: [Stage 2 design](docs/trivia-game-hltd.md#owner-access-and-deployment),
> [reviewed proxy choice](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7759173073)
> and [Google CLI reference](https://docs.cloud.google.com/sdk/gcloud/reference/run/services/proxy).
> Status: local implementation guidance, validated with a stand-in; live cloud
> behavior is unverified. Mānava retains approval, publication, and merge authority.

## Browser module validation

The browser entry point is `browser/index.html`. Its `trivia-api-base` meta
value is blank by default, so requests go to `/api/v1/rounds` on the page's
origin. Set it before serving the page to use a different HTTP(S) base URL
or a same-origin path prefix; the browser adds `/api/v1/rounds` to that base.
Do not put credentials in this setting.

Run `node --test tests/browser-round.test.mjs` from the repository root with
Node.js. The tests drive the browser script through stubbed DOM events and
REST responses; no packages, bank, or running API are needed. Real-backend
wiring and the integrated browser suite are covered above.

## Local question bank (backend development)

From the repository root, with Python 3.11 or later in an active virtual
environment:

```shell
python -m pip install -r requirements-test.txt
python -B -m unittest discover -s tests -v
```

The Python suite uses validated synthetic banks and in-process ASGI requests.
It does not need a real bank, a running server, or cloud access.

- **Seed-bank handoff (#9):** Follow the [authorized local setup instructions](docs/local-seed-bank.md)
  to request the reviewed file from the owner. A clean checkout does not
  contain the file.
- **API integration (#10):** Pass the configured local file path to
  `DiskQuestionBankProvider(path).load()`. The returned mapping holds questions
  indexed by difficulty and stored position, with choices in display order.
  Keep `correct_choice_id` backend-only. Map `BankUnavailableError` to the HLTD
  `503 BANK_UNAVAILABLE` response, not a raw exception. A successful load is
  shared by providers using the same normalized absolute path for the life of
  the process; restart to pick up a replacement at that path. Failed loads
  publish nothing, and a later call may retry.

## Round API handoff

![KARMA कर्म — Karma, lemma karman. Dictionary gloss: action, work, deed, function, duty, practice. A light Wiki and document header using the Karma role icon; project metaphor: ascending steps for approved implementation.](https://raw.githubusercontent.com/breierron/kriyastack/main/assets/headers/karma-wiki-light.svg)

For the launcher in [#12](https://github.com/breierron/kriyastack-trivia/issues/12),
install `requirements.txt` and include the router **once** in the FastAPI
application for each serving process:

```python
from trivia.question_bank import DiskQuestionBankProvider
from trivia.round_api import create_round_router

app.include_router(create_round_router(DiskQuestionBankProvider(configured_bank_path)))
```

The router already owns `/api/v1/rounds` and starts no server on import. Follow
[HLTD §§3–4](docs/trivia-game-hltd.md#3-bank-and-round-model) for requests and
responses. Treat `roundId` as opaque and pass it only in `X-Round-ID`; do not log
bodies or round ID headers. The API does not keep the display name. Round state
is in memory and does not survive expiry, restart, or a request landing in
another worker. The test seams are a validated provider, a monotonic clock in
seconds, and an offset draw called with the exclusive limit `25`.

> **Role:** Karma — implementation; **authenticated account:** @breierron;
> **date:** 2026-12-17.
> **Contribution and public rationale:** Documented the import seam so the
> launcher can compose the approved API without owning round state.
> **Craft and learning note:** A single router owns the store and error
> handling, leaving sibling routes and server configuration alone.
> **Sources:** [#10](https://github.com/breierron/kriyastack-trivia/issues/10),
> [HLTD §§3–4](docs/trivia-game-hltd.md#3-bank-and-round-model).
> **Status and limits:** Implementation handoff; no HLTD decision changed.
> Real-bank and browser-through-launcher checks are outside #10.
> **Authority:** Mānava retains approval, publication, and merge decisions.

## Pinned cloud question bank

![KARMA कर्म — Karma, lemma karman. Dictionary gloss: action, work, deed, function, duty, practice. A light Wiki and document header using the Karma role icon; project metaphor: ascending steps for approved implementation.](https://raw.githubusercontent.com/breierron/kriyastack/main/assets/headers/karma-wiki-light.svg)

Stage 2 uses the API-only ASGI factory `trivia.cloud:create_app`. Configure
all three values in the revision:

| Environment variable | Value |
| --- | --- |
| `TRIVIA_BANK_BUCKET` | Private bucket name, without `gs://` |
| `TRIVIA_BANK_OBJECT` | Exact object name, including any prefix |
| `TRIVIA_BANK_GENERATION` | Exact positive decimal object generation, not `latest` |

Startup rejects missing, empty, or whitespace-only bucket and object names.
It also rejects a generation that is missing, contains anything other than
ASCII digits, or is not greater than zero. Startup does not fully validate
nonblank bucket or object names or check whether the pinned object exists.

The factory is separate from `python -m trivia`, which still starts the local
GUI and uses its local Parquet path. The cloud factory serves no GUI or bank
files. Its serving command uses the revision's `PORT` (POSIX shell example):

```sh
python -m uvicorn trivia.cloud:create_app --factory --host 0.0.0.0 --port "$PORT" --workers 1 --no-access-log
```

For the authorized Cloud Run deployment, use ADC from the attached runtime
service account with read-only access scoped to the private bank. Do not set
credential-file overrides or grant the browser bucket access. The client is
created on first valid round start, not at server startup. It requests only
the selected generation with a matching generation precondition and reuses
the Stage 1 Parquet validation. Concurrent first-use requests share one load
per pin per process; a validated bank is reused without further reads.

Missing, unreadable or malformed data returns `503 BANK_UNAVAILABLE`.
Failures do not cache a bank or fall back to disk, `latest`, or another pin.
Each attempt makes one SDK download call with SDK storage retries disabled
and a 10-second transport timeout (not an end-to-end deadline). Subsequent
round starts retry only after 1, 2, 4, then at most 8 seconds between failed
attempts; there is no background retry. Application logs contain only failure
categories. Keep SDK/HTTP diagnostic logging off; SDK debug or info messages
can include request URLs. Replace or roll back a bank by starting a revision
with its reviewed pin, not by refreshing the cache in place.

> **Revision (2026-12-17):** Karma — implementation; authenticated account
> `@breierron`. [#19](https://github.com/breierron/kriyastack-trivia/issues/19)
> implements the [Stage 2 bank lifecycle](docs/trivia-game-hltd.md#bank-lifecycle-and-rollback).
> The Python suite above uses a fake SDK client and synthetic Parquet.
> Independent integrity evidence, real grants, generation retention, and
> live rollout/rollback checks were not established here. Mānava retains
> approval, publication, and merge authority.

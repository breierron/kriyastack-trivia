# kriyastack-trivia

A browser-based trivia game about laboratory science and computer engineering.
The trivia project owns the game and uses Kriya Stack's engineering workflow.

See the [Trivia Game high-level technical design and delivery roadmap](docs/trivia-game-hltd.md)
for the local-first design and the staged path to Google Cloud.

## Browser module validation

The browser entry point is `browser/index.html`. Its `trivia-api-base` meta
value is blank by default, so requests go to `/api/v1/rounds` on the page's
origin. Set it before serving the page to use a different HTTP(S) base URL
or a same-origin path prefix; the browser adds `/api/v1/rounds` to that base.
Do not put credentials in this setting.

Run `node --test tests/browser-round.test.mjs` from the repository root with
Node.js. The tests drive the browser script through stubbed DOM events and
REST responses; no packages, bank, or running API are needed. Real-backend
wiring and the integrated browser run are tracked in [#12](https://github.com/breierron/kriyastack-trivia/issues/12).

## Local question bank (backend development)

From the repository root, with Python 3.11 or later in an active virtual
environment:

```shell
python -m pip install -r requirements-test.txt
python -B -m unittest discover -s tests -v
```

The Python suite uses validated synthetic banks and in-process ASGI requests.
It does not need a real bank, a running server, or cloud access.

- **Seed-bank handoff (#9):** Use `trivia.question_bank.BANK_SCHEMA` when
  constructing the Arrow table. Call `validate_question_bank(table)` before
  publication; it returns a read-only bank or raises `BankValidationError`.
  The Parquet schema must use the named fields and required nesting in
  [HLTD §3](docs/trivia-game-hltd.md#3-bank-and-round-model). Question IDs use
  URL-unreserved ASCII characters and cannot be `.` or `..`; authors must
  keep IDs stable across bank versions.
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

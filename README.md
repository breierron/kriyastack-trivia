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
python -m pip install -r requirements.txt
python -B -m unittest discover -s tests -v
```

- **Seed-bank handoff (#9):** Use `trivia.question_bank.BANK_SCHEMA` when
  constructing the Arrow table. Call `validate_question_bank(table)` before
  publication; it returns a read-only bank or raises `BankValidationError`.
  The Parquet schema must use the named fields and required nesting in
  [HLTD §3](docs/trivia-game-hltd.md#3-bank-and-round-model). Question IDs use
  URL-unreserved ASCII characters and cannot be `.` or `..`; authors must
  keep IDs stable across bank versions.
- **API handoff (#10):** Pass the configured local file path to
  `DiskQuestionBankProvider(path).load()`. The returned mapping holds questions
  indexed by difficulty and stored position, with choices in display order.
  Keep `correct_choice_id` backend-only. Map `BankUnavailableError` to the HLTD
  `503 BANK_UNAVAILABLE` response, not a raw exception. A successful load is
  shared by providers using the same normalized absolute path for the life of
  the process; restart to pick up a replacement at that path. Failed loads
  publish nothing, and a later call may retry.

Tests generate synthetic banks in temporary directories. This work does not
ship a seed file, round engine, API routes, GUI, or cloud provider.

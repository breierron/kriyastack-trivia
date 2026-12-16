# Trivia Game high-level technical design

![KARMA कर्म — Karma, lemma karman. Dictionary gloss: action, work, deed, function, duty, practice. A light Wiki and document header using the Karma role icon; project metaphor: ascending steps for approved implementation.](https://raw.githubusercontent.com/breierron/kriyastack/main/assets/headers/karma-wiki-light.svg)

**Reviewed design · Lab & Logic**

This Markdown is the authoritative design and delivery roadmap. The PDF is a
review copy, not a second source of truth. This draft describes planned
behavior, not a running application. The trivia repository owns the game; Kriya
Stack uses its design and delivery evidence for a workflow experiment.

## 1. Player experience and launch boundaries

**Accepted:** Enter a nonblank display name and choose Easy, Medium, or Hard.
Answer five multiple-choice questions, one at a time, then see the total correct
out of five. Replay returns to setup and starts a new round; closing the tab
ends the player's interaction. The name is a display label, not a sign-in.
Content covers laboratory science and computer engineering. Every round
includes both subjects.

The first deliverable is a complete local game. Cloud play is owner-only.
Accounts, leaderboards, multiplayer, payments, a public demo, a launch
database, BigQuery, Iceberg, and a separate GUI hosting service are not launch
requirements. [Issue #1](https://github.com/breierron/kriyastack-trivia/issues/1)
covers design and delivery planning, not application implementation, question
publication, cloud provisioning, IAM changes, deployment, or automation.

## 2. Application architecture

**Accepted:** Maintain two separate source modules in this repository:

- **GUI — plain HTML, CSS, and JavaScript.** Owns setup, progress, answer
  submission, results, errors, and replay. It uses a configurable API base URL
  that defaults to its own origin. It never reads the bank or scores answers.
- **REST API — Python and FastAPI.** Owns validation, question selection, round
  state, scoring, and data access. A provider reads one standalone Parquet file
  using PyArrow: disk locally, private Cloud Storage in the cloud. The provider
  is a dependency of the API, not a third application module.

### Application diagram: three play paths

This diagram shows which components a player uses and who can invoke the cloud
service or read its data. It reflects the staged design in Issue #1; the local
proxy is proposed, and the hosted owner browser flow must still be proven.

```mermaid
flowchart TD
  localGui["Local GUI"] -->|Local only| localApi["Local FastAPI"]
  localApi -->|Read| disk[("Disk Parquet")]
  localGui -->|Cloud mode| proxy["Local proxy<br/>(proposed)"]
  proxy -->|Owner invocation| iam{"Cloud Run IAM"}
  owner(["Owner browser"]) -->|Owner invocation| iam
  iam --> cloudApi["Cloud Run API<br/>Stages 2 and 3"]
  iam --> hostedGui["Hosted GUI<br/>Stage 3"]
  hostedGui -->|Same origin| cloudApi
  cloudApi -->|Runtime identity · read only| bucket[("Private Cloud Storage<br/>Parquet")]

  classDef neutral fill:#f6f8fa,stroke:#1f2328,color:#1f2328
  classDef service fill:#ddf4ff,stroke:#0969da,color:#1f2328
  classDef data fill:#dafbe1,stroke:#1a7f37,color:#1f2328
  classDef decision fill:#fff8c5,stroke:#9a6700,color:#1f2328
  classDef proposed fill:#ffebe9,stroke:#cf222e,color:#1f2328
  class localGui,owner neutral
  class localApi,cloudApi,hostedGui service
  class disk,bucket data
  class iam decision
  class proxy proposed
```

Arrows show requests or reads; cylinders are data stores. The API and hosted
GUI are two modules in **one** Cloud Run service, both behind IAM. A same-origin
API request from the hosted page is still subject to the service's access
check. Identity acquisition, resource names, and instance routing are omitted;
see the [open decisions](#7-decisions-for-review).

## 3. Bank and round model

**Accepted:** The same bank contract applies to disk and cloud. Cache a
validated bank in memory per process or instance; do not read storage per
question or answer. There are exactly 25 ordered questions at each difficulty,
75 total. Choose one uniform integer `start` in `0..24` for the selected
difficulty. The five questions are the entries at `(start + i) % 25`, for
`i = 0..4`. For example, start `23` yields `23, 24, 0, 1, 2`. Use stored order,
never file traversal order or independent draws. Validate at publication that
all 25 possible five-question windows at each difficulty include both
subjects. Reject a bank that fails this check rather than filtering or
redrawing at runtime.

**Accepted Parquet schema:** One row per question; all fields and list elements
are required. Both providers use these stored names. The API maps only
player-facing fields to its camelCase response contract.

| Field | Type | Validation |
| --- | --- | --- |
| `question_id` | string | Nonblank, stable, safe as one URL path segment, unique across the bank |
| `difficulty` | string | `easy`, `medium`, or `hard` |
| `position` | int32 | Exactly one row for each position `0..24` per difficulty |
| `subject` | string | `laboratory_science` or `computer_engineering`; every possible round includes both |
| `prompt` | string | Nonblank text |
| `choices` | list of structs | Exactly four in display order; each has nonblank strings `choice_id` and `text`; IDs stable and unique within the question |
| `correct_choice_id` | string | Matches exactly one listed choice ID; backend only |

Reject unreadable Parquet, missing or incompatible fields, nulls, invalid
values, duplicate IDs or positions, and any difficulty with a missing or extra
row. Validate the whole bank before making it available; do not serve partial
data. Pin the bank version using the file reference in deployment
configuration rather than adding a version field to every row.

**Accepted round behavior:** Each round keeps its original five questions and
answer keys even if a different bank is deployed. Accept one choice per
question; each correct answer adds one point, and each incorrect answer adds
zero. The result is a count from zero to five. Keep rounds in memory only.
Restarts, expiry, or a request reaching another process or instance may lose
the round. Cross-instance resume is not a launch requirement.

**Recommended state model:** Store an opaque round ID, difficulty, immutable
reference to the selected questions and bank version, current position, accepted
choice IDs and receipts, score, and expiry. Keep the display name only in GUI
memory once the server has validated it for setup; it is not needed to score.
Serialize mutations for each round so accepting a choice, updating the score,
and advancing are one operation. Keep receipts through completion until expiry
so the final submission can also be retried.

**Accepted limits:** Expire each round 30 minutes after creation or the last
newly accepted answer; the final answer starts the 30-minute completed-result
window. Reads and retries do not reset expiry. Each backend process keeps at
most 100 unexpired rounds, including completed rounds. Remove expired entries
before admitting a new round. At capacity, reject the new start with a
retryable response rather than evicting an existing round.

## 4. REST contract

The following paths, fields, and status codes are the **accepted launch contract**.
Bodies are JSON. Paths below are relative to `/api/v1/rounds`. Start returns
the opaque, unpredictable `roundId` in its body. Subsequent requests pass it as
`X-Round-ID`, not in a URL; the GUI keeps it in memory. Treat the ID as sensitive
correlation data, not a substitute for cloud invocation authorization.

| Request | Input and successful response |
| --- | --- |
| `POST /api/v1/rounds` | JSON `displayName` and `difficulty`. Trim the name and require 1–40 characters and a supported difficulty. `201`: `roundId` (string) and `totalQuestions` (`5`). |
| `GET /current-question` | `200` during play: `state` (`active`), `questionNumber` (`1..5`), `totalQuestions` (`5`), `questionId`, `prompt`, and `choices` (array of `choiceId` and `text`). Once complete: `200` with `state` (`complete`) only. Reads do not advance. |
| `PUT /answers/{questionId}` | JSON `choiceId` (string). `200`: receipt with `questionId`, `answeredCount` (`1..5`), and `state` (`active` or `complete` at the time of acceptance). |
| `GET /result` | `200` after five accepted answers: `correctCount` (`0..5`) and `totalQuestions` (`5`). Reads do not mutate the round. |

Question and choice IDs and prompts are strings. Responses never include the
bank, answer keys, correct choice IDs, or per-question correctness. The GUI
formats the numeric result. Recommended response cache policy: `Cache-Control:
no-store` for round responses, including errors.

### Failures and retries

Use an application error body with a stable string `code` and a short safe
`message`. Do not echo submitted values, bank details, or raw exceptions.
IAM or proxy failures may come from outside the application and need not use
this envelope.

| Response | Meaning and GUI action |
| --- | --- |
| `422 INVALID_INPUT` | Malformed input, invalid setup fields, a missing or malformed round header, or a choice not on the current question. Correct the input; nothing advances. |
| `409 ANSWER_ALREADY_ACCEPTED` | An accepted question was resubmitted with a different choice. The original stands; fetch current state. |
| `409 QUESTION_NOT_CURRENT` | An unaccepted question ID is not the current question (unknown, out of sequence, or the round is already complete). Fetch current state. |
| `409 ROUND_IN_PROGRESS` | Result requested early. Fetch the current question. |
| `404 ROUND_UNAVAILABLE` | A well-formed ID has no live round here: unknown, expired, or lost. Explain that the round cannot be resumed and return to setup on confirmation. |
| `503 BANK_UNAVAILABLE` | No valid bank could be loaded for a new round. Show a temporary setup error and offer retry; do not create a round from incomplete data. |
| `503 ROUND_CAPACITY_REACHED` | The process has 100 unexpired rounds. Explain that a new round could not be started and offer retry; existing rounds are unaffected. |
| `401` or `403` outside the app | Owner invocation could not be established. Explain that cloud access needs attention; do not present this as a lost round. |

After resolving a live round, check prior acceptance for the question before
checking the current position. If the **same** choice was already accepted,
return its original `200` receipt without advancing or scoring again, even
after completion. A lost answer response is recovered by retrying the same
`PUT` with the same round, question, and choice, then reading current state
rather than treating the receipt as up to date. Disable duplicate UI actions
while submitting, but enforce these guarantees on the server. If the accepting
instance is gone, return the lost-round path instead of recreating state.

An interrupted `GET` can be retried. A lost start response is different: the GUI
does not know the new ID. Do not retry `POST` silently; offer an explicit fresh
start and let any orphaned round expire. On network failure, retain the current
view and pending choice until a retry or explicit return to setup. Replay does
not reuse a round ID.

## 5. Startup, cloud operation, and safeguards

### Local startup

**Accepted:** After documented dependency installation, `python -m trivia`
serves both modules at `http://127.0.0.1:8000` and uses the local Parquet
provider with no cloud credentials. The GUI uses the same-origin API by
default; the local provider reads `data/questions.parquet` relative to the
repository root. Allow local port and bank-path overrides and document their
configuration keys and prerequisites in Stage 1. Cloud mode uses Cloud Run's
`PORT` and a pinned private Cloud Storage object instead of these local
defaults. The source modules stay separate even when served by the same local
process. Document how a clean checkout obtains its authorized local seed bank;
the local GUI must not serve that file as an asset. Someone with access to the
local file can read its keys outside the GUI.

### Owner access and deployment

**Accepted:** Deploy only the API to Cloud Run first. Use Cloud Run IAM as the
starting design and grant invocation to the owner's Google identity, not to the
public. Use a separate runtime service identity with read-only access scoped to
the private question data. Use the attached identity (ADC), not embedded
credentials. Runtime data access does not confer invocation rights; owner
invocation is not the data access mechanism. The browser does not need bucket
access. Keep artifact publication permissions separate from the runtime reader.

The planned GCP development project name and preferred project ID are
`lab-and-logic-dev`. The project has not been created. Verify that the ID is
available globally during approved Stage 2 provisioning; confirm an alternate
ID with the owner if needed.

Deploy the service and keep the question bucket in **`us-central1` (Iowa)**.
Use `lab-and-logic` for the Cloud Run service, `lab-and-logic-runtime` for
its runtime service account, and `lab-and-logic-dev-questions` for the
private bucket if the bucket name is available. The project and bucket name
availability checks are provisioning tasks, not completed checks.

| Google Cloud product | Role in the launch plan |
| --- | --- |
| Cloud Run (`run.googleapis.com`) | Required to deploy and run the owner-only API, then add the GUI to the same service. |
| Cloud Storage (`storage.googleapis.com`) | Required for the private, versioned Parquet bank. |
| Artifact Registry (`artifactregistry.googleapis.com`) and Cloud Build (`cloudbuild.googleapis.com`) | Use Cloud Run source deployment with Google buildpacks. Cloud Build builds the image and Artifact Registry stores it. A Dockerfile is not planned for the first deployment. |
| Cloud Logging and Cloud Monitoring | Use the built-in Cloud Run logs and metrics; no application-side integration is planned. |

**Stage 2 browser path to prove:** Try
[`gcloud run services proxy`](https://docs.cloud.google.com/sdk/gcloud/reference/run/services/proxy)
first. Serve the local GUI and its API relay on one loopback origin. The relay
forwards the API prefix through the local authenticated proxy to the fixed
Cloud Run service using the owner's invocation credential server-side. The
browser calls the local origin, not Cloud Run directly. No CORS allowance is
needed for this same-origin arrangement, and no Google credential belongs in
browser code, storage, or configuration. Limit forwarding to the intended
service and validate the loopback host and browser origin; do not expose a
general-purpose credentialed proxy. Prove sign-in, invocation, and renewal
before adding sign-in infrastructure.

**Stage 3 prerequisite — high risk:** Same-origin hosting avoids CORS but does
not authenticate a browser. Before committing to the hosted GUI
implementation, run a separately approved proof of concept. Karma's
read-only research identified [direct Cloud Run Identity-Aware Proxy (IAP)](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run)
as a candidate that does not require a separate load balancer. It is not
selected or proven for this project. A normal browser session must let the
owner sign in, load the page and assets, and complete and replay a round.
Anonymous and non-owner sessions must be denied both GUI and API access. Do
not use manually injected authorization headers or credentials in GUI code.
Retest the local GUI against the protected service; IAP can change the
programmatic authentication requirements. Document OAuth and IAM setup,
additional services and costs, and rollback. Bring the tradeoff back to the
owner before selecting an approach. If it is not acceptable, retain the
Stage 2 service and defer hosted play rather than making it public.

### Bank lifecycle and rollback

1. **Version:** Manually validate and publish each candidate file before
   promotion. Reference an immutable versioned object (or a pinned object
   generation) in revision configuration, not a mutable `latest` object.
   Record the revision-to-bank pairing and retain a tested prior version.
2. **Load and refresh:** On first use, share one load per process, validate, and
   cache the selected version. Promote a new bank through a revision or
   restart with a new pinned reference, not an in-place refresh of active
   rounds. Smoke-test the candidate before routing normal play to it. In-flight
   requests and rounds may still be interrupted at revision or instance
   changes; verify the restart message rather than promising continuity.
3. **Failed load:** Do not activate a malformed bank or fall back silently to
   a different version. Return `BANK_UNAVAILABLE` when the selected bank
   cannot be loaded; retry with bounded backoff and log only safe operational
   categories. A process with a validated cache can continue using it without
   touching storage. Test failures with a controlled candidate, not by
   corrupting the known-good object.
4. **Roll back:** Restore the last tested revision and pinned bank reference,
   verify access and a complete round, and check that a lost round can restart.
   Retain the backend-only revision as the Stage 3 rollback target. After that
   rollback, hosted play is unavailable by design; verify local GUI play
   against the restored API.

### Cost and privacy controls

- Start with scale-to-zero and one Cloud Run service. Accept cold starts and
  measure first-round load time. Use one cached bank per instance, no external
  round store, and no always-on GUI service. Before rollout, propose instance,
  resource, request, and retention limits; estimate storage and logging costs
  and set a **US$5/month GCP budget alert**. The alert is not a spending cap.
- Keep display names, choices, and round IDs out of application logging and
  stored evidence. Do not log bodies, round ID headers, or credentials at the
  proxy or API. Review platform logging separately. Render bank and player
  text as text, not markup. Retain only sanitized operational categories and
  aggregate metrics; no persistent browser storage for player state or tokens.
- Verify that the runtime can read the pinned object but cannot modify it, and
  that neither the browser nor the public can read the bank. Verify the app
  serves only player-facing question fields, not private bank files or answer
  keys. These are future implementation checks, not claims about a live service.

## 6. Delivery roadmap and acceptance checks

### Roadmap diagram: evidence needed to move on

This diagram shows the prerequisite result from each stage in Issue #1. Arrows
are delivery dependencies, not existing GitHub links or approval to build.

```mermaid
flowchart TD
  local["1 · Playable Local Trivia<br/>Proof: complete and replay locally"]
  backend["2 · Trivia Backend on Google Cloud<br/>Proof: private API round from local GUI"]
  auth{"Owner browser sign-in<br/>proof required"}
  hosted["3 · Lab & Logic Hosted on Google Cloud<br/>Proof: hosted replay and local GUI retest"]
  local -->|Verified game and bank contract| backend
  backend -->|Verified private backend and local access| auth
  auth -->|Proof accepted by owner| hosted

  classDef stage fill:#ddf4ff,stroke:#0969da,color:#1f2328
  classDef decision fill:#fff8c5,stroke:#9a6700,color:#1f2328
  class local,backend,hosted stage
  class auth decision
```

### 1. Playable Local Trivia

Define the shared contract and seed bank; build the disk provider, round engine,
and API; connect the separate GUI; document local setup and startup.

- From a clean checkout, complete and replay a round at each difficulty. Run a
  browser test covering setup, five successive questions, score, and replay.
- Test all 25 starting positions with a controllable start selector, including
  wraparound, both-subject coverage, and all-correct, all-wrong, and mixed
  scores. Test bank rejection for bad counts, order, IDs, choices, keys,
  missing subject coverage in any round, and unreadable files.
- Contract-test invalid and stale submissions, same-choice replay (including
  the last answer), competing choice submissions, early results, lost-round
  handling, and answer-key isolation. Verify reads do not advance and a failed
  submission does not score. Exercise retry after a dropped answer response.
  Test expiry without waiting in real time, admission at capacity without
  evicting a live round, and the default loopback startup and overrides.

### 2. Trivia Backend on Google Cloud

Use Stage 1's verified game and contract. Set up private data and read-only
runtime access; implement the cloud provider; deploy the API alone; prove the
authenticated local GUI path.

- Complete a round from the local GUI against the deployed API with the owner
  identity. Verify anonymous and non-owner denial, no browser-held Google
  credential, and separation of invocation from runtime data access.
- Verify reuse of a validated cache, the pinned-bank and rollback process, a
  controlled bank load failure, and a lost round with a working restart path.
  Check errors and logs for leaks of player data, credentials, or answer keys.

### 3. Lab & Logic Hosted on Google Cloud

Use Stage 2's verified owner-only backend and local access path. Obtain owner
acceptance of the separately approved browser authentication proof first.
Then add the GUI to the existing service without adding a separate GUI host.

- As owner, load the hosted GUI and complete and replay a round. Verify both
  hosted assets and API deny anonymous and non-owner callers. Complete a round
  from the local GUI against the same cloud API again.
- Document the owner hosting workflow and verify rollback to the backend-only
  release, with local GUI play still working and the hosted GUI no longer
  served.

### Review and tracking gate

1. Compare the design with the starter, decisions, and Issue #1. Render both
   inline diagrams from this Markdown; verify labels and connectors are legible
   on portrait pages and no labels, tables, or links are clipped.
2. Generate the complete PDF review copy from this design, open it in Mānava's
   browser. Mānava approved PDF v5 and the tracking setup in the
   [review go-ahead on Issue #1](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7759219764).
   The reviewed PDF need not be committed.
3. Use the tracking Issues below for the work breakdown, observable exit
   checks, and prerequisite results. The reviewed PDF attachment is tracked
   in the [delivery setup handoff](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7759357731).
   These planning records do not authorize implementation.
4. Route the eventual documentation PR through Sūtra to Dharma before Mānava's
   merge decision. Link design, decision, and eventual completion evidence back
   to [the workflow experiment](https://github.com/breierron/kriyastack/issues/192)
   and [its readiness review](https://github.com/breierron/kriyastack/issues/193).
   Capture workflow evidence as well as playability: approvals, recorded
   starts, real dependencies, PR transitions, validation, review, and manual
   handoffs or field limitations.

| Delivery stage | GitHub milestone | Tracking issue |
| --- | --- | --- |
| 1 | [Playable Local Trivia](https://github.com/breierron/kriyastack-trivia/milestone/1) | [Stage 1 tasks](https://github.com/breierron/kriyastack-trivia/issues/2) |
| 2 | [Trivia Backend on Google Cloud](https://github.com/breierron/kriyastack-trivia/milestone/2) | [Stage 2 tasks](https://github.com/breierron/kriyastack-trivia/issues/3) |
| 3 | [Lab & Logic Hosted on Google Cloud](https://github.com/breierron/kriyastack-trivia/milestone/3) | [Stage 3 tasks](https://github.com/breierron/kriyastack-trivia/issues/4) |

## 7. Decisions for review

| When | Decision or proof still needed |
| --- | --- |
| Before cloud rollout | Verify project and bucket name availability and a successful buildpacks source deployment. Verify the pinned-bank and rollback process, runtime access scope, budget alert, and an owner round from the local GUI through the authenticated proxy. Measure whether normal single-owner play can finish on the proposed in-memory deployment before choosing worker and instance settings. |
| Before committing to Stage 3 | Prove owner browser authorization for the GUI and API under a separate approved task. Check direct Cloud Run IAP as a candidate, preserve local-to-cloud play, and have the owner decide on any additional cost or infrastructure. |

## 8. Provenance and review record

The [starter HLTD, concept draft v0.1](https://github.com/user-attachments/files/36407174/Trivia.Game_.High-Level.Technical.Design.pdf)
was [shared in Kriya Stack #192](https://github.com/breierron/kriyastack/issues/192#issuecomment-7752869750).
It established the player journey, separation of the browser and backend, and
provider boundary. Its API was illustrative; its generated visual is not
reused. Read the Issue #1 decision sequence in order:

1. [Initial module and GUI decisions](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7758418225).
2. [Python/FastAPI and standalone Parquet revision](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7758544296),
   superseding Node/Express, local JSON, and BigQuery/Iceberg.
3. [Owner-only access](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7758553138),
   superseding the direct cross-origin browser proposal.
4. [Question count, stored order, and wraparound](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7758599716),
   superseding independent draws.
5. [Backend-first, three-stage rollout](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7758628142),
   superseding the two-stage plan.
6. [Owner approval of revised scope](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7758738834)
   and [recorded draft start](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7758757647).
7. [High-risk hosted browser authentication feedback](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7758957420)
   and [review decisions and Karma's research](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7759037429).
8. [Reviewed Parquet schema](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7759077790).
9. [Development GCP project name](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7759109026).
10. [Round limits and local startup defaults](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7759130604).
11. [Stage 2 location, resource names, build, and proxy choices](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7759173073).
12. [Owner review of PDF v5 and tracking go-ahead](https://github.com/breierron/kriyastack-trivia/issues/1#issuecomment-7759219764).

- **Role:** Karma — documentation implementation
- **Authenticated account:** @breierron
- **Date:** 2026-12-15
- **Contribution:** Consolidated the design, proposed contracts, and staged
  acceptance checks; added original Mermaid sources and a README link.
- **Public rationale:** Make the agreed local-first plan and owner-only cloud
  boundaries reviewable before any delivery records or implementation.
- **Craft and learning note:** Separate access from data reads and use a
  distinct proof at each stage. Treat an unproven browser access path as a
  decision, not a feature already delivered.
- **Sources:** Starter HLTD and Issue #1 decision and approval records above.
- **Status:** Reviewed design, not a deployment or implementation record.
- **Uncertainty and limits:** Open decisions are listed above. No player data,
  credentials, raw interactions, or starter artwork are included.
- **Authority:** Mānava retains design, publication, approval, and merge
  authority; this draft does not grant permission to build or deploy.

![SŪTRA सूत्र — thread / connecting line. A light Wiki and document header using the Sūtra thread icon.](https://raw.githubusercontent.com/breierron/kriyastack/main/assets/headers/sutra-wiki-light.svg)

> **Revision — Sūtra, @breierron, 2026-12-15:** Recorded the owner's review
> decisions and added the hosted browser authentication proof to the roadmap.
> This review revision closes the launch name, subject mix, API and startup,
> bank publication, budget alert, Parquet schema, and cloud rollout choices.
> Karma's documented IAP option
> is a candidate, not a deployment decision. Mānava retains approval;
> no credentials, cloud changes, or live authentication tests were involved.

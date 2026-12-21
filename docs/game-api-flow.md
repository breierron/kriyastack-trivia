# Private game API: test and demo

![KARMA कर्म — Karma, lemma karman. Dictionary gloss: action, work, deed, function, duty, practice. A light Wiki and document header using the Karma role icon; project metaphor: ascending steps for approved implementation.](https://raw.githubusercontent.com/breierron/kriyastack/main/assets/headers/karma-wiki-light.svg)

Use this guide to show that an already authorized owner can complete a
five-question round and that an anonymous caller cannot start one. This is a
backend check, not a deployment runbook or a full operational retest.

## What talks to what

- **Local-only play:** `python -m trivia` serves the GUI and game API from
  one local process. It reads the authorized local Parquet file. It does not
  contact Google and needs no Google credentials.
- **Private cloud play:** The local GUI talks to a Python relay on loopback.
  The relay forwards game requests to the authenticated Google Cloud CLI
  proxy at `127.0.0.1:8080` (fixed for the GUI relay). The proxy uses the
  active CLI account; the browser and relay do not need a Google token.
  Cloud Run checks invocation permission
  before the API can handle the request. The API uses its own runtime identity
  (via Application Default Credentials) to read the exact configured
  generation of the private question bank, with no fallback to another
  generation or a local bank. The Cloud Run service does not host the GUI.
- **This curl demo:** curl calls the same kind of proxy directly, without the
  GUI or relay and without copying credentials. It can use a separate free
  loopback port, such as `18080`. The anonymous check instead
  calls the Cloud Run URL directly, so the proxy cannot authenticate it.

## 1. Confirm the target and open the proxy

Use a trusted workstation and the existing, authorized owner CLI session.
Do not grant access or change configuration for this demo. You need a
supported Google Cloud CLI with its Cloud Run proxy, Bash, curl, and Python 3.
On Windows, use **Ubuntu under WSL** for the proxy and the Bash walkthrough.
From PowerShell, enter it with `wsl.exe -d Ubuntu`. Keep both terminals in
the same Ubuntu environment. The walkthrough uses Bash syntax, not PowerShell
syntax (`curl` may also be a PowerShell alias).

In the first Ubuntu terminal, run `command -v gcloud`. Use a native Linux CLI,
not the Windows SDK found via the WSL `PATH`. If the result is missing or
points to the Windows SDK, use the absolute path to an approved native CLI.
If you don't have one, use Google's
[versioned Linux archive instructions](https://docs.cloud.google.com/sdk/docs/downloads-versioned-archives#installation_instructions)
to choose the archive for your architecture and extract it under a user-owned
Linux directory. You can run `google-cloud-sdk/bin/gcloud` directly without
`sudo`, a system install, or changing your `PATH` or shell profile.

If the native CLI isn't on your Linux `PATH`, set `gcloud_bin` to its absolute
path first, for example `gcloud_bin="$HOME/tools/google-cloud-sdk/bin/gcloud"`.
Verify the CLI version and look for `cloud-run-proxy` in the
[local component list](https://docs.cloud.google.com/sdk/gcloud/reference/components/list#--only-local-state),
which shows only installed components. If missing in an approved user-owned
archive install, run
`"$gcloud_bin" components install cloud-run-proxy` using Google's
[component install instructions](https://docs.cloud.google.com/sdk/gcloud/reference/components/install)
and verify again. If the component manager is unavailable (for example with
an APT-managed install), use an approved archive install instead; don't change
system packages for this demo.

Confirm locally that this CLI's active account is already authorized as the
owner, then check the live target. If the intended account isn't active,
stop and follow the owner's existing sign-in procedure; don't copy tokens
or grant access.

```bash
gcloud_bin=${gcloud_bin:-$(command -v gcloud)}
"$gcloud_bin" version
"$gcloud_bin" components list --only-local-state --filter='id:cloud-run-proxy'
"$gcloud_bin" auth list --filter=status:ACTIVE --format='value(account)'
"$gcloud_bin" run services describe lab-and-logic --project lab-and-logic-dev --region us-central1 --format='yaml(status.url,status.traffic)'
```

In [#45's verified backend record](https://github.com/breierron/kriyastack-trivia/issues/45#issuecomment-7900213703),
`lab-and-logic-issue45-direct` was verified; [#23's restore record](https://github.com/breierron/kriyastack-trivia/issues/23#issuecomment-7900419134)
confirmed that revision again at 100% of normal traffic. Before continuing,
confirm the URL is the expected `https://…run.app` service URL from the
owner's handoff and that the verified revision serves 100% of normal traffic.
If the target, active identity, or traffic differs, stop and confirm the new
baseline with the owner. Don't reroute traffic.

Choose a free port from `1024` to `65535`, other than the GUI relay's fixed
upstream port `8080`. Leave existing listeners running, including any
proxy on `8080`. Start a new curl-only proxy with
[`gcloud run services proxy --port`](https://docs.cloud.google.com/sdk/gcloud/reference/run/services/proxy#--port)
and leave the first terminal open:

```bash
demo_port=18080
if [[ $demo_port =~ ^[1-9][0-9]{3,4}$ ]] &&
   (( demo_port >= 1024 && demo_port <= 65535 && demo_port != 8080 )) &&
   listeners=$(ss -Hltn "sport = :$demo_port") && [[ -z $listeners ]]; then
  "$gcloud_bin" run services proxy lab-and-logic --project lab-and-logic-dev --region us-central1 --port "$demo_port"
else
  printf 'Cannot confirm a free demo port; choose another port or check ss.\n' >&2
fi
```

In the second Ubuntu terminal, set the same port and check the listener:

```bash
demo_port=18080
ss -ltn "sport = :$demo_port"
```

Proceed only if the proxy you just started reports the expected Cloud Run
URL and the listener is at `127.0.0.1` on your chosen port, not a wildcard
address. If the proxy exits or the port is taken, choose another free port
in both terminals. Don't send requests to an unknown listener. Loopback
doesn't authenticate other local processes. Stop only the proxy you started,
with Ctrl+C in its terminal.

## 2. Play one round, then check denial

Paste this **whole block** into the second Bash terminal. Use the synthetic
name `Demo Player`, the `easy` difficulty, and the first offered choice each
time. That's a scoring smoke test, not a test of a particular answer key.
The block asks for the verified URL from step 1 and exits on a failed check.
It prints statuses, progress, and the score (for local viewing only), not
headers, IDs, prompts, choices, or raw response bodies. Use a shell without
tracing; don't add curl verbosity or record the terminal.

```bash
(
  set +x
  set -eE
  step='Demo proxy port'
  trap 'printf "FAIL: %s\n" "$step" >&2' ERR
  [[ ${demo_port:-} =~ ^[1-9][0-9]{3,4}$ ]]
  (( demo_port >= 1024 && demo_port <= 65535 && demo_port != 8080 ))
  step='Cloud Run URL'
  read -r -p 'Verified Cloud Run service URL: ' cloud_url
  [[ $cloud_url =~ ^https://[a-z0-9-]+\.a\.run\.app/?$ ]]
  rounds='/api/v1/rounds'
  base="http://127.0.0.1:$demo_port$rounds"
  start='{"displayName":"Demo Player","difficulty":"easy"}'
  json='Content-Type: application/json'

  # Capture the body and status separately, without printing the body.
  call() {
    local response
    response=$(curl -q --noproxy '*' --silent --show-error --max-time 45 \
      --write-out '\n%{http_code}' "$@")
    status=${response##*$'\n'}
    body=${response%$'\n'*}
    printf '%s: HTTP %s\n' "$step" "$status"
  }

  field() {
    python3 -c '
import json, sys
try:
    value = json.load(sys.stdin)
    for key in sys.argv[1:]:
        value = value[int(key)] if isinstance(value, list) else value[key]
    if type(value) not in (str, int):
        sys.exit(1)
except (ValueError, KeyError, IndexError, TypeError):
    sys.exit(1)
print(value)
' "$@" <<< "$body"
  }

  step='Start round'
  call -X POST -H "$json" --data-binary "$start" "$base"
  [[ $status == 201 && $(field totalQuestions) == 5 ]]
  round_id=$(field roundId)
  [[ $round_id =~ ^[A-Za-z0-9_-]{43}$ ]]
  round_header="X-Round-ID: $round_id"

  step='Early result'
  call -H "$round_header" "$base/result"
  [[ $status == 409 && $(field code) == ROUND_IN_PROGRESS ]]

  for n in 1 2 3 4 5; do
    step="Fetch question $n"
    call -H "$round_header" "$base/current-question"
    [[ $status == 200 && $(field state) == active &&
       $(field questionNumber) == "$n" && $(field totalQuestions) == 5 ]]
    question_id=$(field questionId)
    choice_id=$(field choices 0 choiceId)
    [[ -n $question_id && -n $choice_id ]]
    answer=$(python3 -c 'import json, sys; print(json.dumps({"choiceId": sys.argv[1]}))' "$choice_id")
    question_path=$(python3 -c 'import sys; from urllib.parse import quote; print(quote(sys.argv[1], safe=""))' "$question_id")

    step="Submit answer $n"
    call -X PUT -H "$round_header" -H "$json" --data-binary "$answer" \
      "$base/answers/$question_path"
    expected=active
    if [[ $n == 5 ]]; then expected=complete; fi
    [[ $status == 200 && $(field questionId) == "$question_id" &&
       $(field answeredCount) == "$n" && $(field state) == "$expected" ]]
  done

  step='Final score'
  call -H "$round_header" "$base/result"
  score=$(field correctCount)
  [[ $status == 200 && $score =~ ^[0-5]$ && $(field totalQuestions) == 5 ]]
  printf 'Private demo score: %s/5\n' "$score"

  step='Missing round ID'
  call "$base/current-question"
  [[ $status == 422 && $(field code) == INVALID_INPUT ]]

  step='Direct anonymous round start'
  call -X POST -H "$json" --data-binary "$start" "${cloud_url%/}$rounds"
  [[ $status == 403 && -z $(field code 2>/dev/null || true) ]]
  printf 'PASS: owner round, game errors, and anonymous denial\n'
)
```

The start response supplies the `roundId` for the `X-Round-ID` header on
every subsequent round request. Every fetch supplies a new `questionId`
for the answer URL and a `choiceId` from that question's `choices` for the
JSON body. The receipt confirms which question was accepted and how many
answers are recorded. It does not reveal correctness. Only the result
reports the aggregate score.

The anonymous request sends ordinary game JSON but no auth header or
cookies. It bypasses the loopback proxy, ignores curl startup config (`-q`
first), bypasses forward proxies, and does not follow redirects. Expect
Cloud Run's platform `403`, not an application JSON error with `code` and
`message` like `ROUND_IN_PROGRESS` or `INVALID_INPUT`. A curl connection
failure or redirect is not denial. An unexpected status is a failure to
investigate, not a reason to change access. A signed-in non-owner denial
was verified separately by [Mānava in #23](https://github.com/breierron/kriyastack-trivia/issues/23#issuecomment-7927873712);
this run does not repeat it or grant any access.

## 3. Record what actually happened

For each row, replace **Not run** with **Pass** or **Fail** only when you
observed the outcome. Keep this table as a local copy or share a sanitized
summary; don't commit a filled-in record.

- Date (with time zone):
- Observed serving revision:
- Shell and CLI version:
- Demo port:
- Sanitized observations:

| Check | Expected | Result |
| --- | --- | --- |
| Owner preflight | Authorized account and verified revision at 100% | Not run |
| Fresh proxy startup | Native Linux CLI starts the proxy on the chosen free IPv4 loopback port and reports the expected service | Not run |
| Start | `201`, new round ID and five questions | Not run |
| Early result | `409 ROUND_IN_PROGRESS` | Not run |
| Fetch and submit 1–5 | Each fetch and receipt `200`; progress 1–5; fifth receipt `complete` | Not run |
| Final result | `200`, score in range 0–5, total 5 | Not run |
| Missing round ID | `422 INVALID_INPUT` | Not run |
| Direct anonymous start | Platform `403`, not a game error | Not run |

If a step fails, capture the step/question number, HTTP status or transport
failure category, known game error code if safely identified, and approximate
timing. Record skipped steps as **Not run**. Don't share URLs containing
identifiers, account details, credentials, headers, raw traces, round IDs,
bank identifiers or contents, answer keys, scores, or player data. A round
is held in memory; `ROUND_UNAVAILABLE` means the old round cannot be
resumed. If a submission outcome is unclear, stop and record it rather than
assuming it worked. If the bank is unavailable, stop; don't change the pin.

GUI replay, credential renewal, recovery, rollback, and the budget check
belong to [#23](https://github.com/breierron/kriyastack-trivia/issues/23), not
this curl demo. The deployment runbook is tracked separately in
[#43](https://github.com/breierron/kriyastack-trivia/issues/43). This guide
does not validate the hosted frontend or repeat a full IAM audit.

## Revision record

- **Role:** Karma — implementation
- **Authenticated account:** `@breierron`
- **Date:** 2026-12-21
- **Contribution:** Added the Milestone 2 backend test and demo guide.
- **Public rationale:** [Approved #44](https://github.com/breierron/kriyastack-trivia/issues/44#issuecomment-7928442086) calls for a repeatable demonstration without deployment steps.
- **Craft and learning note:** Separate the authenticated and anonymous paths, and carry IDs forward without displaying them in the demo transcript.
- **Sources:** [#45 deployment verification](https://github.com/breierron/kriyastack-trivia/issues/45#issuecomment-7900213703), [#23 restore evidence](https://github.com/breierron/kriyastack-trivia/issues/23#issuecomment-7900419134) and [owner verification](https://github.com/breierron/kriyastack-trivia/issues/23#issuecomment-7927873712), and the [round API](../trivia/round_api.py).
- **Status:** The author and [independent reviewer](https://github.com/breierron/kriyastack-trivia/pull/46#issuecomment-7928708182) passed the original live API flow on `lab-and-logic-issue45-direct` using the existing authenticated Ubuntu/WSL proxy. The guide now explains how to use a native CLI on a separate free port without disturbing that listener.
- **Uncertainty and limits:** An independent fresh proxy startup and walkthrough with the revised instructions are pending. The original run is not proof of fresh startup or of all access and operational controls.
- **Authority:** Karma implemented the approved guide; Mānava retains approval, publication, and merge authority.

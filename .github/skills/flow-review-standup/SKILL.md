---
name: flow-review-standup
description: Run a Lab & Logic standup or flow review; publish a verified public summary to the trivia Wiki for an explicit human standup unless read-only.
---

# Lab & Logic standup

<img src="https://raw.githubusercontent.com/breierron/kriyastack/main/assets/headers/karma-wiki-light.svg" alt="KARMA कर्म — Karma, lemma karman. Dictionary gloss: action, work, deed, function, duty, practice. A light Wiki and document header using the Karma role icon; project metaphor: ascending steps for approved implementation."> **Karma**

Use this skill only for the current standup in `breierron/kriyastack-trivia`.
The approval on [trivia issue #37](https://github.com/breierron/kriyastack-trivia/issues/37#issuecomment-7845623227)
covers a new summary for each explicit human standup under the rules below.
It does not cover schedules, old reports, or another repository's Wiki.

## Choose the mode before reading evidence

| Trigger | Chat report | Wiki |
|---|---|---|
| Current, explicit human `standup` | Yes | Try to publish after the public-evidence check |
| `standup read-only`, flow review alone, or uncertain intent | Yes | Do not read or write |
| Agent-only request without a current explicit human standup | Yes | Do not read or write |

A coordinator may relay the current human request; its own request is not
proof that a person asked. Do not recover invocation authority from old chats.
Neither mode changes Issues, PRs, approval records, access, or credentials.

## Report in chat

Read only current evidence relevant to the requested scope: Issues, native
status and dependencies, linked PRs and checks, and repository state. Start
with scope and snapshot time with timezone. Summarize recent movement,
active work, blockers, and what could move next. Link to evidence, distinguish
proposals from decisions, and say when a fact or status cannot be verified.
Do not treat an approved action as performed. End with the Wiki result.

## Check the public summary before writing

Read [the copy-ready template](standup-template.md) only in publish mode.
Write a short summary from public evidence, not from a copy of the chat.
Fetch every exact evidence and asset URL while signed out, without cookies
or credentials. Do not fetch a URL that is itself private or contains a
token. Check the final destination and content: a login redirect, generic
index, or signed-in `gh` result is not proof. Verify that every material
claim is supported by what a public reader can see. A proposal remains a
proposal, and an unverifiable blocker is not a public fact.

Before any Wiki write, inspect the exact Markdown of both changes, including
the title, scope, dates, alt text, backlinks, and new index line. Exclude
private-derived claims (even paraphrases), chat transcripts, credentials,
local paths, question-bank contents and answers, and restricted or
unverifiable links. Do not hint at excluded private topics. If no meaningful
summary can pass this check, make no Wiki writes and report
`Not published — public evidence could not be verified.` Do not publish
elsewhere. Recheck the outgoing text if it changes.

## Publish and verify only the current entry

1. Use only `https://github.com/breierron/kriyastack-trivia.wiki.git`. Discover
   the default branch with `git ls-remote --symref <wiki-remote> HEAD`.
   Use a fresh temporary Git checkout of that branch; inspect only
   `Standups.md` and the candidate filename, not old entries or the rest of
   the Wiki. Stop if the ref or index is missing or unexpected.
2. Name the new page `Standup-YYYY-MM-DD-HHMMSS-UTC.md` with the actual
   snapshot time in UTC. If the filename already exists, stop; do not
   overwrite it or publish a duplicate. Link the entry back to
   [Standups](https://github.com/breierron/kriyastack-trivia/wiki/Standups).
3. Add one link under `## Entries` in `Standups.md`, ordered by snapshot
   time, newest first. Use the full public trivia Wiki URL for that exact
   page, without `.md`. On the initial index only, replace the original
   no-summaries placeholder paragraph with the heading and first link;
   preserve attribution and navigation. If the index has another layout
   and safe insertion is unclear, stop rather than restructuring it.
4. Stage only `Standups.md` and the new entry. Check the staged path list
   and exact diff. Commit both together and push normally to the discovered
   default branch. Never force-push, change access, or retry an ambiguous
   push. On a confirmed failure, report `Not published` with the reason.
5. Confirm the remote branch contains the intended commit. Fetch the exact
   public entry and index signed out. Compare the rendered entry's title,
   summary text, timestamp, and link destinations with the vetted outgoing
   entry, allowing only rendering differences such as whitespace. Check that
   the index links to that entry. A page that renders but has changed text
   or links does not pass. Return the link as published only after these
   checks pass. If the result is uncertain, say publication could not be
   verified; do not claim either success or that nothing was written.

Clean up the temporary checkout. No GitHub Issues, PRs, or Wiki pages outside
the two intended Wiki paths are changed by the ceremony.

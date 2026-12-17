# Authorized local seed bank

![KARMA कर्म — Karma, lemma karman. Dictionary gloss: action, work, deed, function, duty, practice. A light Wiki and document header using the Karma role icon; project metaphor: ascending steps for approved implementation.](https://raw.githubusercontent.com/breierron/kriyastack/main/assets/headers/karma-wiki-light.svg)

The public checkout does not contain the Lab & Logic seed bank. To request
access, contact Mānava (`@breierron`). If you need to make contact on
[#9](https://github.com/breierron/kriyastack-trivia/issues/9), ask the owner
to arrange a private handoff; do not post transfer details there. The owner
decides who may receive the exact reviewed artifact and how to transfer it
outside the repository. These instructions do not grant access or indicate
that a file is ready to distribute.

1. Once the owner supplies the reviewed file, create `data/` at the root of
   your checkout and copy the file to `data/questions.parquet` without
   re-exporting or modifying it. If the owner supplies a checksum, verify it
   against your copy.
2. From the repository root, run `git check-ignore -v -- data/questions.parquet`.
   It should show the repository's ignore rule. This rule guards against
   accidental staging; it is not access control. Never force-add the file,
   place it in browser assets, or attach it to tickets, logs, or test evidence.
   Anyone with a copy can read the answer keys.
3. Use this same path and handoff for
   [#12 clean-checkout setup](https://github.com/breierron/kriyastack-trivia/issues/12).
   No cloud credentials are needed for the local workflow.

## Before the owner hands off a bank

The [HLTD §3](trivia-game-hltd.md#3-bank-and-round-model) contract still applies.
When preparing a bank, use `trivia.question_bank.BANK_SCHEMA` and preserve
stable, URL-safe question IDs (not `.` or `..`). Validate the exact Parquet
file using `DiskQuestionBankProvider(path).load()` in a fresh process. This
uses the #8 shared validator to check all 25 cyclic five-question windows per
difficulty, including wraparound. It is not a content or permissions review.

Record a human review for accuracy, clarity, difficulty, and permission to
distribute privately. Revalidate the exact artifact approved for handoff
after review, and keep the review record and artifact identity off public
surfaces. If the bytes change, confirm that review applies to the new file
and revalidate it before distribution. Public evidence should contain only
sanitized results, not any question or answer content.

## Provenance

- **Role:** Karma — implementation
- **Authenticated account:** `@breierron`
- **Date:** 2026-12-17
- **Contribution:** Documented local retrieval, placement, and validation.
- **Public rationale:** #9 needs a reproducible local setup without publishing
  the bank or making the browser a data provider.
- **Craft and learning note:** Separate the ignore rule, mechanical contract
  checks, human review, and owner-controlled transfer; none replaces the others.
- **Sources:** Issues #8, #9, and #12; HLTD §§3 and 5.
- **Status:** Handoff instructions; not an artifact approval.
- **Uncertainty and limits:** The owner chooses the private transfer method;
  integrated play and startup validation are #12 work.
- **Authority:** Mānava retains approval, distribution, and merge decisions.

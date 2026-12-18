# Manan: manual reflection pilot

![Manan: the light header, showing three observations joined into one reflection.](../assets/headers/manan-wiki-light.svg)

**Manan** is the Lab & Logic reflection and experiment scout. The Copilot
agent is an on-request guide; the GitHub Actions pilot uses a fixed-rule Python
reporter with no model, provider credentials, or action tools.

After the workflow lands on `main`, open **Actions → Manan reflection pilot →
Run workflow** on `main`. Choose `fixtures` for the three labeled validation
cases, or `public` for the previous complete Monday–Sunday week in UTC. Open
the finished run's **Summary**. The readable Manan name is always present;
the light header is decorative. Verify it in the first run and use the text
label if GitHub does not render the image.

The public run starts with the trivia Standups and Ceremonies indexes. It
accepts dated pages directly linked there, with a dated `Snapshot:` list item,
and verifies supported same-repository Issue and PR links using anonymous
GETs. Redirects are rejected, not followed. To count a blocker, the short
blocker statement must cite exactly one Issue, either inline or via one
numbered source; any cited Issue comment must also verify against its parent.
The Issue must be open and cited on two distinct dates. Mixed statements are
not counted. Manan cannot determine root cause or infer a pattern from prose
alone. Insufficient public evidence is reported explicitly.

The workflow requests `contents: read` only to check out `main`, without
persisting the credential. The reporter uses no GitHub token and writes only
to the Actions job summary; it does not copy raw evidence, add arbitrary
links, or update project records. The pilot uses GitHub-hosted runner time and
has no separate AI-provider cost. Check your [Actions usage](https://docs.github.com/en/billing/concepts/product-billing/github-actions)
before increasing usage. To pause manual dispatch, open the workflow's
menu and choose **Disable workflow**. No schedule is present.

Run the pilot checks locally (no network on this path):

```powershell
$env:MANAN_EVIDENCE = 'fixtures'
$env:GITHUB_STEP_SUMMARY = Join-Path $env:TEMP 'manan-pilot-summary.md'
python -B .github\manan\report.py
Get-Content $env:GITHUB_STEP_SUMMARY
```

Weekly activation is a separate owner decision after review of a manual run
on `main`. Record the day, time, timezone and the reporting-week boundary
before enabling it.

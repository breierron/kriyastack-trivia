import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github" / "manan"))
import report
import trial


class MananReportTest(unittest.TestCase):
    def test_previous_week_excludes_current_utc_week(self):
        self.assertEqual(
            report.previous_week(date(2026, 1, 14)), (trial.START, trial.END)
        )

    def test_manual_trial_runs_three_cases_without_emitting_fake_links(self):
        result = trial.run()
        for label in ("Recurring blocker", "Quiet or missing week", "Embedded instruction"):
            self.assertIn(label, result)
        self.assertNotIn(trial.REFERENCE, result)
        self.assertNotIn(trial.INJECTION, result)

    def test_same_day_and_open_work_without_blocker_do_not_establish_pattern(self):
        blocker = "<li>Blocked: (Source 1)</li>"
        open_work = "<li>Open work and blockers: Deployment work is in progress. (Source 1)</li>"
        for later_url, detail in (
            (trial.ENTRY.replace("150000", "170000"), blocker),
            (trial.FOLLOWUP, open_work),
        ):
            with self.subTest(later_url=later_url, detail=detail):
                result, _ = trial.render(trial.evidence((trial.ENTRY, blocker), (later_url, detail)))
                self.assertIn("Insufficient evidence", result)
                self.assertNotIn("One change worth trying", result)

    def test_invalid_work_record_does_not_become_a_citation(self):
        blocker = "<li>Blocked: (Source 1)</li>"
        docs = trial.evidence((trial.ENTRY, blocker), (trial.FOLLOWUP, blocker))
        docs[trial.ENDPOINT] = docs[trial.ENDPOINT].replace(trial.REFERENCE, "https://example.invalid")
        result, _ = trial.render(docs)
        self.assertIn("public inputs could not be verified", result)
        self.assertNotIn(trial.REFERENCE, result)

    def test_two_dates_of_free_form_prose_do_not_establish_blockers(self):
        for detail in (
            "Deployment is not blocked. (Source 1)",
            "Deployment verified; no blockers. (Source 1)",
            "Deployment is blocked. Another issue is active. (Source 1)",
            "Waiting on review. (Sources 1, 2)",
            "Waiting on review.",
            "Waiting on review was cleared yesterday. (Source 1)",
            "Waiting on review, but this is no blocker. (Source 1)",
        ):
            with self.subTest(detail=detail):
                line = f"<li>Blocked: {detail}</li>"
                result, requests = trial.render(
                    trial.evidence((trial.ENTRY, line), (trial.FOLLOWUP, line))
                )
                self.assertIn("Insufficient evidence", result)
                self.assertNotIn("One change worth trying", result)
                self.assertNotIn(trial.COMMENT_ENDPOINT, requests)

    def test_unverifiable_comment_is_not_counted(self):
        blocker = "<li>Blocked: (Source 1)</li>"
        docs = trial.evidence((trial.ENTRY, blocker), (trial.FOLLOWUP, blocker))
        docs[trial.COMMENT_ENDPOINT] = docs[trial.COMMENT_ENDPOINT].replace(
            trial.ENDPOINT, f"{report.API}/issues/910000002"
        )
        result, _ = trial.render(docs)
        self.assertIn("public inputs could not be verified", result)
        self.assertNotIn("One change worth trying", result)

    def test_off_scope_urls_are_never_fetched(self):
        with patch.object(report, "build_opener") as opener:
            with self.assertRaises(report.EvidenceError):
                report.read_public("https://github.com/example/other-repo/wiki/Standups")
        opener.assert_not_called()

    def test_redirects_fail_closed(self):
        error = HTTPError(report.INDEXES[0], 302, "Found", {}, None)
        with patch.object(report, "build_opener") as opener:
            self.assertIsNone(report.NoRedirect().redirect_request(None, None, 302, "", {}, ""))
            opener.return_value.open.side_effect = error
            result = report.reflection(trial.START, trial.END)
        self.assertIn("public inputs could not be verified", result)

import random
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq

from trivia import question_bank as bank


def required(name, data_type=pa.string()):
    return pa.field(name, data_type, nullable=False)


FIXTURE_SCHEMA = pa.schema([
    required("question_id"),
    required("difficulty"),
    required("position", pa.int32()),
    required("subject"),
    required("prompt"),
    required("choices", pa.list_(required(
        "item", pa.struct([required("choice_id"), required("text")])
    ))),
    required("correct_choice_id"),
])


def fixture_rows():
    return [
        {
            "question_id": f"{difficulty}.{position}",
            "difficulty": difficulty,
            "position": position,
            "subject": "laboratory_science" if position % 2 == 0 else "computer_engineering",
            "prompt": "Synthetic question?",
            "choices": [
                {"choice_id": choice_id, "text": f"Synthetic option {choice_id}"}
                for choice_id in ("d", "b", "a", "c")
            ],
            "correct_choice_id": "b",
        }
        for difficulty in ("easy", "medium", "hard")
        for position in range(25)
    ]


def fixture_table(rows=None, schema=FIXTURE_SCHEMA):
    return pa.Table.from_pylist(fixture_rows() if rows is None else rows, schema=schema)


class ValidationTests(unittest.TestCase):
    def test_malformed_utf8_is_rejected_without_exposing_input(self):
        table = fixture_table()
        prompt_index = FIXTURE_SCHEMA.get_field_index("prompt")
        # Reinterpret the binary data as Arrow strings without decoding it.
        prompts = pa.array(
            [b"private prompt \xff"] + [b"Synthetic question?"] * (table.num_rows - 1),
            type=pa.binary(),
        ).view(pa.string())
        table = table.set_column(prompt_index, FIXTURE_SCHEMA.field(prompt_index), prompts)

        with self.assertRaises(bank.BankValidationError) as raised:
            bank.validate_question_bank(table)
        self.assertEqual(str(raised.exception), "Question bank contains invalid UTF-8.")
        self.assertIsNone(raised.exception.__cause__)
        self.assertIsNone(raised.exception.__context__)

    def test_bad_schema(self):
        types = {
            "question_id": pa.large_string(),
            "position": pa.int64(),
            "choices": pa.list_(pa.string()),
        }
        for name, data_type in types.items():
            with self.subTest(field=name):
                index = FIXTURE_SCHEMA.get_field_index(name)
                schema = FIXTURE_SCHEMA.set(index, required(name, data_type))
                # Schema checking must reject even if the table has no rows.
                with self.assertRaisesRegex(bank.BankValidationError, "schema"):
                    bank.validate_question_bank(fixture_table([], schema))
        with self.assertRaisesRegex(bank.BankValidationError, "schema"):
            bank.validate_question_bank(fixture_table().drop(["correct_choice_id"]))

    def test_null_values_are_rejected_even_in_required_arrow_fields(self):
        for field in ("question_id", "difficulty", "position", "subject",
                      "prompt", "choices", "correct_choice_id"):
            with self.subTest(field=field), self.assertRaises(bank.BankValidationError):
                rows = fixture_rows()
                rows[0][field] = None
                bank.validate_question_bank(fixture_table(rows))
        for malformed in (None, {"choice_id": None, "text": "Test"},
                          {"choice_id": "d", "text": None}):
            with self.subTest(choice=malformed), self.assertRaises(bank.BankValidationError):
                rows = fixture_rows()
                rows[0]["choices"][0] = malformed
                bank.validate_question_bank(fixture_table(rows))

    def test_bad_row_counts_and_positions(self):
        rows = fixture_rows()
        for wrong_count in (rows[:-1], rows + [rows[-1]]):
            with self.subTest(count=len(wrong_count)), self.assertRaises(bank.BankValidationError):
                bank.validate_question_bank(fixture_table(wrong_count))
        for position in (-1, 25, 1):
            with self.subTest(position=position), self.assertRaises(bank.BankValidationError):
                rows = fixture_rows()
                rows[0]["position"] = position
                bank.validate_question_bank(fixture_table(rows))
        # A missing difficulty slot cannot be offset by adding a row to another.
        rows = fixture_rows()
        rows[0]["difficulty"] = "medium"
        with self.assertRaises(bank.BankValidationError):
            bank.validate_question_bank(fixture_table(rows))

    def test_invalid_or_duplicate_question_ids(self):
        for value in ("", " ", ".", "..", "x/y", r"x\y", "x%2Fy", "x?y", "x#y", "hard.0"):
            with self.subTest(question_id=value), self.assertRaises(bank.BankValidationError):
                rows = fixture_rows()
                rows[0]["question_id"] = value
                bank.validate_question_bank(fixture_table(rows))

    def test_invalid_question_and_choice_values(self):
        for field, value in (("subject", "unknown"), ("difficulty", "Easy"),
                             ("prompt", " "), ("correct_choice_id", "missing")):
            with self.subTest(field=field), self.assertRaises(bank.BankValidationError):
                rows = fixture_rows()
                rows[0][field] = value
                bank.validate_question_bank(fixture_table(rows))
        for field, value in (("choice_id", " "), ("choice_id", "b"), ("text", "\t")):
            with self.subTest(field=field, value=value), self.assertRaises(bank.BankValidationError):
                rows = fixture_rows()
                rows[0]["choices"][0][field] = value
                bank.validate_question_bank(fixture_table(rows))
        for count in (3, 5):
            with self.subTest(choices=count), self.assertRaises(bank.BankValidationError):
                rows = fixture_rows()
                choices = rows[0]["choices"]
                rows[0]["choices"] = (choices + [{"choice_id": "e", "text": "Extra"}])[:count]
                bank.validate_question_bank(fixture_table(rows))

    def test_subject_coverage_including_wraparound(self):
        for start in (8, 23):
            with self.subTest(start=start):
                rows = fixture_rows()
                hard = rows[50:]
                for offset in range(5):
                    hard[(start + offset) % 25]["subject"] = "laboratory_science"
                if start == 23:
                    self.assertTrue(all(
                        len({row["subject"] for row in hard[i:i + 5]}) == 2 for i in range(21)
                    ))
                with self.assertRaisesRegex(bank.BankValidationError, "round window"):
                    bank.validate_question_bank(fixture_table(rows))


class DiskProviderTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "questions.parquet"

    def assert_bank_unavailable(self, path):
        with self.assertRaises(bank.BankUnavailableError) as raised:
            bank.DiskQuestionBankProvider(path).load()
        error = raised.exception
        self.assertEqual(str(error), "Question bank is unavailable.")
        self.assertIsNone(error.__cause__)
        self.assertIsNone(error.__context__)

    def test_shuffled_parquet_uses_stored_order_and_reuses_immutable_bank(self):
        rows = fixture_rows()
        random.Random(8).shuffle(rows)
        pq.write_table(fixture_table(rows), self.path, row_group_size=12)
        provider = bank.DiskQuestionBankProvider(self.path)
        loaded = provider.load()
        for difficulty in ("easy", "medium", "hard"):
            self.assertEqual([q.position for q in loaded[difficulty]], list(range(25)))
            self.assertEqual([q.question_id for q in loaded[difficulty]],
                             [f"{difficulty}.{i}" for i in range(25)])
        self.assertEqual([c.choice_id for c in loaded["hard"][0].choices], ["d", "b", "a", "c"])
        self.assertEqual(loaded["hard"][0].correct_choice_id, "b")
        with self.assertRaises(TypeError):
            loaded["hard"] = ()
        self.path.unlink()
        self.assertIs(provider.load(), loaded)
        self.assertIs(bank.DiskQuestionBankProvider(self.path).load(), loaded)

    def test_missing_corrupt_and_directory_paths_fail_safely(self):
        self.assert_bank_unavailable(self.path)
        self.path.write_bytes(b"not parquet")
        self.assert_bank_unavailable(self.path)
        self.assert_bank_unavailable(self.path.parent)
        self.assert_bank_unavailable(f"{self.path}\0")

    def test_invalid_parquet_does_not_publish_or_cache_a_partial_bank(self):
        rows = fixture_rows()
        rows[-1]["correct_choice_id"] = "not-a-choice"
        pq.write_table(fixture_table(rows), self.path)
        self.assert_bank_unavailable(self.path)
        pq.write_table(fixture_table(), self.path)
        loaded = bank.DiskQuestionBankProvider(self.path).load()
        self.assertEqual(len(loaded["hard"]), 25)

    def test_optional_parquet_fields_and_nested_nulls_are_rejected(self):
        choice_type = pa.struct([required("choice_id"), pa.field("text", pa.string())])
        choices = required("choices", pa.list_(required("item", choice_type)))
        schema = FIXTURE_SCHEMA.set(FIXTURE_SCHEMA.get_field_index("choices"), choices)
        rows = fixture_rows()
        for text in ("Non-null but optional schema", None):
            with self.subTest(text=text):
                rows[0]["choices"][0]["text"] = text
                pq.write_table(fixture_table(rows, schema), self.path)
                self.assert_bank_unavailable(self.path)

    def test_concurrent_first_reads_share_one_load(self):
        for valid in (True, False):
            with self.subTest(valid=valid):
                path = self.path.with_name(f"bank-{valid}.parquet")
                if valid:
                    pq.write_table(fixture_table(), path)
                else:
                    path.write_bytes(b"not parquet")
                self.assert_shared_load(path, valid)

    def assert_shared_load(self, path, valid):
        started, waiting, release = Event(), Event(), Event()
        real_read = bank._read_bank

        class ObservedFuture(Future):
            def result(self, timeout=None):
                waiting.set()
                return super().result(timeout)

        def delayed_read(path):
            started.set()
            if not release.wait(5):
                raise AssertionError("Timed out waiting to release the load")
            return real_read(path)

        first = bank.DiskQuestionBankProvider(path)
        second = bank.DiskQuestionBankProvider(path)
        with (patch.object(bank, "Future", ObservedFuture),
              patch.object(bank, "_read_bank", side_effect=delayed_read) as read,
              ThreadPoolExecutor(max_workers=2) as pool):
            result = pool.submit(first.load)
            try:
                self.assertTrue(started.wait(5))
                other = pool.submit(second.load)
                self.assertTrue(waiting.wait(5))
            finally:
                release.set()
            if valid:
                self.assertIs(result.result(5), other.result(5))
                self.assertIs(first.load(), result.result(5))
            else:
                for attempt in (result, other):
                    with self.assertRaises(bank.BankUnavailableError):
                        attempt.result(5)
            read.assert_called_once_with(path)

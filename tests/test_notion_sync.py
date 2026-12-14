import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

ns = load("evidence-check/notion_sync.py")

DS = "11111111-2222-3333-4444-555555555555"
TARGET_DS = "99999999-8888-7777-6666-555555555555"
ID_A = "aaaaaaaabbbbccccddddeeeeeeeeeeee"
ID_B = "bbbbbbbbccccddddeeeeffffffffffff"
SYNCED = "cccccccc-dddd-eeee-ffff-000000000000"
PR_URL = "https://github.com/org/repo/pull/7"
BODY = "## Evidence\nhttps://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee"


def config(**overrides):
    base = {
        "notion_sync_token": "w", "github_token": "g", "repository": "org/repo", "data_source_id": DS,
        "section": "Evidence", "pr_url_property": "PR", "pr_relation_property": "",
    }
    return {**base, **overrides}


def evidence_page(ds=DS, url=None, related=()):
    return {
        "parent": {"type": "data_source_id", "data_source_id": ds},
        "properties": {
            "Name": {"type": "title", "title": [{"plain_text": "Login flow"}]},
            "PR": {"type": "url", "url": url},
            "GitHub": {"type": "relation", "relation": [{"id": i} for i in related], "has_more": False},
        },
    }


def synced_row(title="Fix login", row_id=SYNCED):
    return {"id": row_id, "properties": {"Name": {"type": "title", "title": [{"plain_text": title}]}}}


class FakeApis:
    def __init__(self, body=BODY, pages=None, rows=None, schema_ok=True, fail_patch=None):
        self.body = body
        self.pages = {ID_A: evidence_page()} if pages is None else pages
        self.rows = [synced_row()] if rows is None else rows
        self.schema_ok = schema_ok
        self.fail_patch = fail_patch
        self.patches: list[tuple[str, dict]] = []
        self.queries: list[dict] = []

    def __call__(self, method, url, token, body=None, headers=None):
        if url.startswith("https://api.github.com"):
            return {"number": 7, "title": "Fix login", "body": self.body, "html_url": PR_URL}
        path = url.split("/v1", 1)[1]
        if method == "GET" and path.startswith("/pages/"):
            page_id = path.rsplit("/", 1)[-1]
            if page_id not in self.pages:
                raise ns.HttpError(404, "missing")
            return self.pages[page_id]
        if method == "GET" and path.startswith("/data_sources/"):
            relation = {"data_source_id": TARGET_DS} if self.schema_ok else {}
            return {"properties": {"GitHub": {"type": "relation", "relation": relation}}}
        if method == "POST" and path == f"/data_sources/{TARGET_DS}/query":
            self.queries.append(body)
            return {"results": self.rows}
        if method == "PATCH":
            if self.fail_patch:
                raise ns.HttpError(self.fail_patch, "boom")
            self.patches.append((path.rsplit("/", 1)[-1], body["properties"]))
            return {}
        raise AssertionError(f"unexpected call {method} {url}")


class SyncTests(unittest.TestCase):
    def run_sync(self, fake, event="pull_request", **overrides):
        with tempfile.TemporaryDirectory() as tmp:
            event_file = Path(tmp) / "event.json"
            event_file.write_text(json.dumps({"pull_request": {"number": 7}}))
            summary = Path(tmp) / "summary.md"
            with mock.patch.object(ns, "request", fake), mock.patch.dict("os.environ", {"GITHUB_STEP_SUMMARY": str(summary)}), \
                    mock.patch("builtins.print") as printed:
                code = ns.run(config(**overrides), event, str(event_file))
            text = summary.read_text() if summary.exists() else ""
        return code, text, [c.args[0] for c in printed.call_args_list]

    def test_sets_the_pr_url(self):
        fake = FakeApis()
        code, summary, _ = self.run_sync(fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.patches, [(ID_A, {"PR": {"url": PR_URL}})])
        self.assertIn("PR url set", summary)

    def test_url_already_set_makes_no_write(self):
        fake = FakeApis(pages={ID_A: evidence_page(url=PR_URL)})
        self.run_sync(fake)
        self.assertEqual(fake.patches, [])

    def test_url_of_another_pr_is_kept(self):
        fake = FakeApis(pages={ID_A: evidence_page(url="https://github.com/org/repo/pull/3")})
        _, summary, _ = self.run_sync(fake)
        self.assertEqual(fake.patches, [])
        self.assertIn("PR url kept (https://github.com/org/repo/pull/3)", summary)

    def test_relation_is_appended_keeping_the_existing_ones(self):
        fake = FakeApis(pages={ID_A: evidence_page(related=["dddddddd-0000-0000-0000-000000000000"])})
        self.run_sync(fake, pr_relation_property="GitHub")
        _, props = fake.patches[0]
        self.assertEqual(props["PR"], {"url": PR_URL})
        self.assertEqual([r["id"] for r in props["GitHub"]["relation"]], ["dddddddd-0000-0000-0000-000000000000", SYNCED])
        self.assertEqual(fake.queries[0]["filter"], {"property": "PR Number", "number": {"equals": 7}})

    def test_relation_already_present_is_not_duplicated(self):
        fake = FakeApis(pages={ID_A: evidence_page(url=PR_URL, related=[SYNCED])})
        self.run_sync(fake, pr_relation_property="GitHub")
        self.assertEqual(fake.patches, [])

    def test_pr_not_in_the_synced_table_sets_only_the_url(self):
        fake = FakeApis(rows=[])
        code, _, printed = self.run_sync(fake, pr_relation_property="GitHub")
        self.assertEqual(code, 0)
        self.assertEqual(fake.patches, [(ID_A, {"PR": {"url": PR_URL}})])
        self.assertTrue(any("not in the synced table" in line for line in printed))

    def test_several_matches_are_told_apart_by_title(self):
        rows = [synced_row("Other repo", "eeeeeeee-0000-0000-0000-000000000000"), synced_row()]
        fake = FakeApis(rows=rows)
        self.run_sync(fake, pr_relation_property="GitHub")
        self.assertEqual(fake.patches[0][1]["GitHub"], {"relation": [{"id": SYNCED}]})

    def test_ambiguous_matches_are_not_guessed(self):
        rows = [synced_row("A", "eeeeeeee-0000-0000-0000-000000000000"), synced_row("B")]
        fake = FakeApis(rows=rows)
        self.run_sync(fake, pr_relation_property="GitHub")
        self.assertEqual(fake.patches, [(ID_A, {"PR": {"url": PR_URL}})])

    def test_page_outside_the_evidence_database_is_left_alone(self):
        fake = FakeApis(pages={ID_A: evidence_page(ds="00000000-0000-0000-0000-000000000000")})
        self.run_sync(fake)
        self.assertEqual(fake.patches, [])

    def test_notion_errors_never_fail_the_job(self):
        code, summary, printed = self.run_sync(FakeApis(fail_patch=400))
        self.assertEqual(code, 0)
        self.assertIn("failed", summary)
        self.assertTrue(any(line.startswith("::warning") for line in printed))

    def test_missing_relation_schema_is_a_warning(self):
        code, _, printed = self.run_sync(FakeApis(schema_ok=False), pr_relation_property="GitHub")
        self.assertEqual(code, 0)
        self.assertTrue(any(line.startswith("::warning") for line in printed))

    def test_unreadable_page_is_a_warning(self):
        code, _, printed = self.run_sync(FakeApis(pages={}))
        self.assertEqual(code, 0)
        self.assertTrue(any(line.startswith("::warning") for line in printed))

    def test_no_token_writes_nothing(self):
        fake = FakeApis()
        code, _, printed = self.run_sync(fake, notion_sync_token="")
        self.assertEqual(code, 0)
        self.assertEqual(fake.patches, [])
        self.assertTrue(any(line.startswith("::warning") for line in printed))

    def test_other_events_do_nothing(self):
        fake = FakeApis()
        self.assertEqual(self.run_sync(fake, event="workflow_dispatch")[0], 0)
        self.assertEqual(fake.patches, [])

    def test_no_evidence_in_the_section_does_nothing(self):
        fake = FakeApis(body="## Overview\nnothing")
        self.assertEqual(self.run_sync(fake)[0], 0)
        self.assertEqual(fake.patches, [])


if __name__ == "__main__":
    unittest.main()

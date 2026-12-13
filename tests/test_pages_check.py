import io
import json
import os
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest import mock

from loader import load

pages = load("pages-check/pages_check.py")

ENV = {
    "REPOSITORY": "Kings-Platform/Demo",
    "TOKEN": "ghs_secret_token_value",
    "GITHUB_SERVER_URL": "https://github.com",
    "GITHUB_API_URL": "https://api.github.com",
}


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def answer(body=None, status=200):
    def urlopen(request, timeout=None):
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "boom", {}, None)
        return Response(json.dumps(body).encode())

    return urlopen


class PagesCheckTests(unittest.TestCase):
    def run_main(self, urlopen):
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.dict(os.environ, ENV), mock.patch.object(pages.urllib.request, "urlopen", urlopen):
            try:
                pages.main()
                code = 0
            except SystemExit as exit_:
                code = exit_.code
        return code, out.getvalue()

    def test_pages_from_actions_passes(self):
        code, out = self.run_main(answer({"build_type": "workflow", "html_url": "https://kings-platform.github.io/Demo/"}))
        self.assertEqual(code, 0)
        self.assertIn("https://kings-platform.github.io/Demo/", out)

    def test_pages_not_enabled_says_what_to_enable_and_that_nothing_was_enabled(self):
        code, out = self.run_main(answer(status=404))
        self.assertEqual(code, 1)
        self.assertIn("not enabled", out)
        self.assertIn("never enables it", out)
        self.assertIn("https://github.com/Kings-Platform/Demo/settings/pages", out)
        self.assertIn("'GitHub Actions'", out)

    def test_pages_from_a_branch_asks_for_the_actions_source(self):
        code, out = self.run_main(answer({"build_type": "legacy"}))
        self.assertEqual(code, 1)
        self.assertIn("from a branch", out)
        self.assertIn("'GitHub Actions'", out)

    def test_another_http_error_names_the_permission(self):
        code, out = self.run_main(answer(status=403))
        self.assertEqual(code, 1)
        self.assertIn("HTTP 403", out)
        self.assertIn("pages: write", out)

    def test_a_network_error_is_an_error(self):
        def offline(request, timeout=None):
            raise urllib.error.URLError("offline")

        code, out = self.run_main(offline)
        self.assertEqual(code, 1)
        self.assertIn("::error", out)

    def test_the_request_is_a_get_with_the_token_in_a_header(self):
        seen = []

        def urlopen(request, timeout=None):
            seen.append(request)
            return Response(b'{"build_type": "workflow"}')

        self.run_main(urlopen)
        self.assertEqual(seen[0].full_url, "https://api.github.com/repos/Kings-Platform/Demo/pages")
        self.assertEqual(seen[0].get_method(), "GET")
        self.assertNotIn(ENV["TOKEN"], seen[0].full_url)


if __name__ == "__main__":
    unittest.main()

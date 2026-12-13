import base64
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from loader import load

rm = load("release-manifest/release_manifest.py")


def openssl_ed25519() -> bool:
    try:
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / "k.pem"
            key.write_bytes(subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519"], capture_output=True, check=True).stdout)
            (Path(tmp) / "m").write_bytes(b"x")
            subprocess.run(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", str(key), "-in", str(Path(tmp) / "m")],
                           capture_output=True, check=True)
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


def generate_pem() -> str:
    return subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519"], capture_output=True, check=True).stdout.decode()


def seed_of(pem: str) -> str:
    """Raw 32-byte seed in base64, read back from the PKCS#8 DER of the PEM."""
    der = base64.b64decode("".join(pem.strip().splitlines()[1:-1]))
    assert der.startswith(rm.PKCS8_PREFIX)
    return base64.b64encode(der[len(rm.PKCS8_PREFIX):]).decode()


NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


class ResolveUrlTests(unittest.TestCase):
    def test_file_placeholder_uses_the_name_github_serves(self):
        self.assertEqual(rm.resolve_url("https://x/d/v1/{file}", Path("dist/My App 1.2.3.zip")), "https://x/d/v1/My.App.1.2.3.zip")

    def test_url_without_placeholder_is_untouched(self):
        self.assertEqual(rm.resolve_url("https://x/a.zip", Path("b.zip")), "https://x/a.zip")


class CanonicalTests(unittest.TestCase):
    def test_sorted_keys_no_spaces_utf8(self):
        self.assertEqual(rm.canonical({"b": "é", "a": 1}), '{"a":1,"b":"é"}'.encode("utf-8"))


@unittest.skipUnless(openssl_ed25519(), "openssl with Ed25519 -rawin not available")
class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.asset = Path(self.tmp.name) / "App 1.2.3.zip"
        self.asset.write_bytes(b"zip-bytes")
        self.pem = generate_pem()

    def build(self, key=None, notes="Fixes"):
        return rm.build_manifest(self.asset, "1.2.3", "https://example.com/App.zip", "stable", notes, key or self.pem, NOW)

    def test_fields_hash_and_size(self):
        m = self.build()
        self.assertEqual(
            set(m), {"version", "channel", "url", "sha256", "size", "published_at", "notes", "signature"})
        self.assertEqual(m["sha256"], hashlib.sha256(b"zip-bytes").hexdigest())
        self.assertEqual(m["size"], 9)
        self.assertEqual(m["published_at"], "2026-01-02T03:04:05Z")
        self.assertEqual((m["version"], m["channel"], m["notes"]), ("1.2.3", "stable", "Fixes"))

    def test_verify_round_trip_with_pem_key(self):
        m = self.build()
        self.assertTrue(rm.verify(m, rm.public_pem(self.pem)))

    def test_raw_base64_seed_signs_like_the_pem(self):
        # Ed25519 is deterministic: both key forms must give the same signature.
        self.assertEqual(self.build(seed_of(self.pem))["signature"], self.build()["signature"])

    def test_tampered_field_fails_verification(self):
        m = self.build()
        m["version"] = "9.9.9"
        self.assertFalse(rm.verify(m, rm.public_pem(self.pem)))

    def test_other_key_fails_verification(self):
        self.assertFalse(rm.verify(self.build(), rm.public_pem(generate_pem())))

    def test_signature_is_over_the_canonical_json(self):
        m = self.build()
        fields = {k: v for k, v in m.items() if k != "signature"}
        with tempfile.TemporaryDirectory() as tmp:
            pub, msg, sig = (Path(tmp) / n for n in ("pub", "msg", "sig"))
            pub.write_text(rm.public_pem(self.pem))
            msg.write_bytes(json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())
            sig.write_bytes(base64.b64decode(m["signature"]))
            subprocess.run(["openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-inkey", str(pub),
                            "-in", str(msg), "-sigfile", str(sig)], capture_output=True, check=True)

    def test_invalid_keys_raise(self):
        for bad in ("not base64 !!", base64.b64encode(b"short").decode(), "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----"):
            with self.subTest(key=bad[:20]), self.assertRaises(rm.ManifestError):
                self.build(bad)

    def run_main(self, **overrides):
        env = {
            "MANIFEST_ASSET_PATH": str(self.asset), "MANIFEST_VERSION": "1.2.3",
            "MANIFEST_ASSET_URL": "https://example.com/App.zip", "MANIFEST_SIGNING_KEY": self.pem,
            "GITHUB_OUTPUT": str(Path(self.tmp.name) / "out"), "PATH": os.environ["PATH"],
        }
        env.update(overrides)
        with mock.patch.dict(os.environ, env, clear=True):
            rm.main()

    def test_main_writes_latest_json_next_to_the_asset_and_the_output(self):
        self.run_main()
        manifest = json.loads((self.asset.parent / "latest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["channel"], "stable")
        self.assertTrue(rm.verify(manifest, rm.public_pem(self.pem)))
        self.assertIn(f"manifest-path={self.asset.parent / 'latest.json'}", (Path(self.tmp.name) / "out").read_text())

    def test_main_fails_clearly_on_missing_and_invalid_key(self):
        for key in ("", "garbage!!"):
            with self.subTest(key=key), self.assertRaises(SystemExit), \
                    mock.patch("sys.stderr") as err:
                self.run_main(MANIFEST_SIGNING_KEY=key)
            written = "".join(c.args[0] for c in err.write.call_args_list)
            self.assertIn("::error title=release-manifest::", written)
            self.assertNotIn("garbage", written)


if __name__ == "__main__":
    unittest.main()

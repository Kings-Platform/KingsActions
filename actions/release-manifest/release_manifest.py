import base64
import binascii
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

# PKCS#8 header of an Ed25519 private key; the 32-byte seed follows it.
PKCS8_PREFIX = bytes.fromhex("302e020100300506032b657004220420")


class ManifestError(Exception):
    pass


def fail(message: str) -> None:
    print(f"::error title=release-manifest::{message}", file=sys.stderr)
    sys.exit(1)


def canonical(fields: dict) -> bytes:
    """The exact bytes that are signed: sorted keys, no spaces, UTF-8 (non-ASCII kept as is)."""
    return json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def resolve_url(template: str, asset: Path) -> str:
    """Fills {file} with the asset name as GitHub serves it: spaces become dots, the rest is URL-encoded."""
    return template.replace("{file}", quote(asset.name.replace(" ", ".")))


def key_to_pem(key: str) -> str:
    """Accepts a PEM or the base64 of the raw 32-byte seed; returns a PKCS#8 PEM."""
    key = key.strip()
    if key.startswith("-----BEGIN"):
        return key + "\n"
    try:
        seed = base64.b64decode(key, validate=True)
    except (binascii.Error, ValueError):
        raise ManifestError("signing-key is neither a PEM nor base64") from None
    if len(seed) != 32:
        raise ManifestError(f"signing-key must be 32 raw bytes in base64, got {len(seed)}")
    body = base64.encodebytes(PKCS8_PREFIX + seed).decode("ascii")
    return f"-----BEGIN PRIVATE KEY-----\n{body}-----END PRIVATE KEY-----\n"


# Ed25519 is not in the stdlib. `openssl pkeyutl -rawin` is on every runner, so the action needs
# no pip install (no network, no extra supply-chain surface); the key goes through a 0600 temp
# file that is removed right after, never through the command line.
def openssl(*args: str) -> bytes:
    try:
        result = subprocess.run(["openssl", *args], capture_output=True)
    except FileNotFoundError:
        raise ManifestError("openssl not found on this runner") from None
    if result.returncode != 0:
        raise ManifestError("openssl failed: " + result.stderr.decode(errors="replace").strip())
    return result.stdout


def write_private(directory: Path, name: str, data: bytes) -> Path:
    path = directory / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return path


def sign(message: bytes, key: str) -> str:
    pem = key_to_pem(key)
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        key_file = write_private(directory, "key.pem", pem.encode())
        message_file = write_private(directory, "message", message)
        try:
            signature = openssl("pkeyutl", "-sign", "-rawin", "-inkey", str(key_file), "-in", str(message_file))
        except ManifestError:
            raise ManifestError("signing-key is not a valid Ed25519 private key") from None
    return base64.b64encode(signature).decode("ascii")


def public_pem(key: str) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        key_file = write_private(Path(tmp), "key.pem", key_to_pem(key).encode())
        return openssl("pkey", "-in", str(key_file), "-pubout").decode()


def verify(manifest: dict, public_key_pem: str) -> bool:
    """Checks `signature` against the canonical JSON of the other fields."""
    fields = {k: v for k, v in manifest.items() if k != "signature"}
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        pub = directory / "pub.pem"
        pub.write_text(public_key_pem)
        message = directory / "message"
        message.write_bytes(canonical(fields))
        sig = directory / "sig"
        sig.write_bytes(base64.b64decode(manifest["signature"]))
        try:
            openssl("pkeyutl", "-verify", "-rawin", "-pubin", "-inkey", str(pub), "-in", str(message), "-sigfile", str(sig))
        except ManifestError:
            return False
    return True


def build_manifest(asset: Path, version: str, url: str, channel: str, notes: str, key: str, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    data = asset.read_bytes()
    fields = {
        "version": version,
        "channel": channel,
        "url": resolve_url(url, asset),
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "published_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "notes": notes,
    }
    return {**fields, "signature": sign(canonical(fields), key)}


def main() -> None:
    env = os.environ
    asset = Path(env["MANIFEST_ASSET_PATH"])
    key = env.get("MANIFEST_SIGNING_KEY", "")
    if not asset.is_file():
        fail(f"asset not found: {asset}")
    if not key.strip():
        fail("signing-key is empty: pass the Ed25519 private key from a secret")
    for name in ("MANIFEST_VERSION", "MANIFEST_ASSET_URL"):
        if not env.get(name, "").strip():
            fail(f"{name.removeprefix('MANIFEST_').lower().replace('_', '-')} is empty")

    try:
        manifest = build_manifest(
            asset, env["MANIFEST_VERSION"], env["MANIFEST_ASSET_URL"],
            env.get("MANIFEST_CHANNEL") or "stable", env.get("MANIFEST_NOTES", ""), key,
        )
    except ManifestError as error:
        fail(str(error))

    target = asset.with_name("latest.json")
    target.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Manifest written to {target} ({manifest['channel']} {manifest['version']}).")

    github_output = env.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"manifest-path={target}\n")


if __name__ == "__main__":
    main()

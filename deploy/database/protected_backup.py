#!/usr/bin/env python3
"""Encrypt, verify, and restore PostgreSQL backup bundles with age.

The encrypted bundle contains only a custom-format dump and its SHA-256
sidecar. Age provides confidentiality and ciphertext integrity, not proof of
who created a backup or evidence that it was copied off host.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "platform" / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.postgres_backup import inspect_backup, restore_backup  # noqa: E402


MEMBERS = ("worldos.dump", "worldos.dump.sha256")
SIGNATURE_NAMESPACE = "worldos-postgres-backup-v1"
PRINCIPAL_RE = re.compile(r"^[A-Za-z0-9._@+-]{1,128}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _age(command: list[str], runner: Callable[..., Any]) -> None:
    try:
        result = runner(command, check=False, capture_output=True, timeout=12 * 60 * 60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"age operation could not complete: {type(exc).__name__}") from exc
    if result.returncode != 0:
        raise RuntimeError(f"age operation failed with exit code {result.returncode}.")


def _ssh_signature_command(
    command: list[str], runner: Callable[..., Any], *, input_bytes: bytes | None = None,
) -> None:
    try:
        result = runner(command, check=False, capture_output=True, timeout=60, input=input_bytes)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"OpenSSH signature operation could not complete: {type(exc).__name__}") from exc
    if result.returncode != 0:
        raise RuntimeError(f"OpenSSH signature operation failed with exit code {result.returncode}.")


def _regular_non_symlink(path: Path, label: str) -> Path:
    if path.is_symlink():
        raise ValueError(f"{label} must not be a symlink")
    resolved = path.resolve()
    if not resolved.is_file():
        raise ValueError(f"{label} must be a regular file")
    return resolved


def sign_encrypted_backup(
    encrypted: str | Path,
    manifest: str | Path,
    signature: str | Path,
    *,
    signing_key: str | Path,
    principal: str,
    ssh_keygen: str = "ssh-keygen",
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Sign a canonical manifest that binds one ciphertext to an allowlisted principal."""
    if not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("principal must be a simple allowlist identity")
    bundle = _regular_non_symlink(Path(encrypted), "encrypted backup")
    if bundle.stat().st_size == 0:
        raise ValueError("encrypted backup must not be empty")
    key = _regular_non_symlink(Path(signing_key), "signing key")
    if key.stat().st_mode & 0o077:
        raise ValueError("signing key permissions must exclude group and other access")
    manifest_path = Path(manifest).absolute()
    signature_path = Path(signature).absolute()
    if manifest_path == signature_path or manifest_path.is_symlink() or signature_path.is_symlink():
        raise ValueError("manifest and signature destinations must be distinct non-symlinks")
    if manifest_path.parent.resolve() != signature_path.parent.resolve():
        raise ValueError("manifest and signature must share one destination directory")
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": 1,
        "format": "worldos_age_tar_v1",
        "ciphertext_sha256": _sha256(bundle),
        "ciphertext_size_bytes": bundle.stat().st_size,
        "principal": principal,
    }
    raw = (json.dumps(document, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    created_manifest = False
    try:
        with tempfile.TemporaryDirectory(prefix=".worldos-sign-", dir=manifest_path.parent) as directory:
            temporary_manifest = Path(directory) / "backup.manifest.json"
            temporary_manifest.write_bytes(raw)
            temporary_manifest.chmod(0o600)
            _ssh_signature_command(
                [ssh_keygen, "-Y", "sign", "-f", str(key), "-n", SIGNATURE_NAMESPACE,
                 "-O", "hashalg=sha512", str(temporary_manifest)], runner,
            )
            temporary_signature = Path(f"{temporary_manifest}.sig")
            if not temporary_signature.is_file() or temporary_signature.is_symlink():
                raise RuntimeError("OpenSSH did not create a regular signature file")
            os.link(temporary_manifest, manifest_path)
            created_manifest = True
            os.link(temporary_signature, signature_path)
    except BaseException:
        if created_manifest:
            manifest_path.unlink(missing_ok=True)
        raise
    return {**document, "manifest_sha256": hashlib.sha256(raw).hexdigest(), "signature_created": True}


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for key, value in pairs:
        if key in output:
            raise ValueError(f"duplicate JSON key: {key}")
        output[key] = value
    return output


def verify_encrypted_backup_signature(
    encrypted: str | Path,
    manifest: str | Path,
    signature: str | Path,
    allowed_signers: str | Path,
    *,
    principal: str,
    ssh_keygen: str = "ssh-keygen",
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Verify the allowlisted principal's signature and exact ciphertext binding."""
    if not PRINCIPAL_RE.fullmatch(principal):
        raise ValueError("principal must be a simple allowlist identity")
    bundle = _regular_non_symlink(Path(encrypted), "encrypted backup")
    if bundle.stat().st_size == 0:
        raise ValueError("encrypted backup must not be empty")
    manifest_path = _regular_non_symlink(Path(manifest), "backup manifest")
    signature_path = _regular_non_symlink(Path(signature), "backup signature")
    signers_path = _regular_non_symlink(Path(allowed_signers), "allowed signers file")
    try:
        raw = manifest_path.read_bytes()
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_json_object)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ValueError(f"backup manifest is invalid: {exc}") from exc
    expected_keys = {"schema_version", "format", "ciphertext_sha256", "ciphertext_size_bytes", "principal"}
    if not isinstance(document, dict) or set(document) != expected_keys:
        raise ValueError("backup manifest fields do not match the supported schema")
    if (document["schema_version"] != 1 or document["format"] != "worldos_age_tar_v1"
            or document["principal"] != principal
            or not isinstance(document["ciphertext_sha256"], str)
            or not SHA256_RE.fullmatch(document["ciphertext_sha256"])
            or not isinstance(document["ciphertext_size_bytes"], int)
            or isinstance(document["ciphertext_size_bytes"], bool)
            or document["ciphertext_size_bytes"] <= 0):
        raise ValueError("backup manifest contains invalid or unexpected values")
    if document["ciphertext_sha256"] != _sha256(bundle) or document["ciphertext_size_bytes"] != bundle.stat().st_size:
        raise ValueError("backup manifest does not bind the exact encrypted backup bytes")
    _ssh_signature_command(
        [ssh_keygen, "-Y", "verify", "-f", str(signers_path), "-I", principal,
         "-n", SIGNATURE_NAMESPACE, "-s", str(signature_path)],
        runner, input_bytes=raw,
    )
    return {
        **document,
        "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "signature_verified": True,
        "verification_scope": "signature verified against supplied allowed-signers policy and principal; signing key custody and operator identity are deployment-owned",
    }


def _add_file(archive: tarfile.TarFile, source: Path, name: str) -> None:
    info = tarfile.TarInfo(name)
    info.size = source.stat().st_size
    info.mode = 0o600
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    info.mtime = 0
    with source.open("rb") as stream:
        archive.addfile(info, stream)


def encrypt_backup(
    backup: str | Path,
    destination: str | Path,
    *,
    recipient: str,
    age: str = "age",
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    source_input = Path(backup)
    target_input = Path(destination)
    if source_input.is_symlink() or Path(f"{source_input}.sha256").is_symlink():
        raise ValueError("plaintext backup and checksum sidecar must not be symlinks")
    if target_input.is_symlink():
        raise ValueError("encrypted backup destination must not be a symlink")
    source = source_input.resolve()
    target = target_input.absolute().resolve()
    if not recipient or recipient.startswith("-"):
        raise ValueError("age recipient must be a non-empty recipient value")
    if source == target:
        raise ValueError("encrypted backup destination must differ from the plaintext dump")
    # Ensure the archive is readable and its sidecar matches before encrypting.
    source_report = inspect_backup(source)
    sidecar = Path(f"{source}.sha256")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".worldos-protected-", dir=target.parent) as temp_dir:
        temp = Path(temp_dir)
        archive_path = temp / "backup.tar"
        encrypted_path = temp / "backup.age"
        with tarfile.open(archive_path, "w", format=tarfile.PAX_FORMAT) as archive:
            _add_file(archive, source, MEMBERS[0])
            _add_file(archive, sidecar, MEMBERS[1])
        archive_path.chmod(0o600)
        _age([age, "--encrypt", "--recipient", recipient, "--output", str(encrypted_path), str(archive_path)], runner)
        if not encrypted_path.is_file() or encrypted_path.stat().st_size == 0:
            raise RuntimeError("age did not create a non-empty encrypted backup")
        encrypted_path.chmod(0o600)
        with encrypted_path.open("rb") as encrypted:
            os.fsync(encrypted.fileno())
        os.link(encrypted_path, target)
        return {
            "format": "worldos_age_tar_v1",
            "ciphertext_sha256": _sha256(target),
            "ciphertext_size_bytes": target.stat().st_size,
            "plaintext_dump_sha256": source_report["sha256"],
        }


def _decrypt_bundle(
    encrypted: Path,
    directory: Path,
    *,
    identity_file: str | Path,
    age: str,
    runner: Callable[..., Any],
) -> Path:
    identity_input = Path(identity_file)
    if identity_input.is_symlink():
        raise ValueError("age identity file must not be a symlink")
    identity = identity_input.resolve()
    if not identity.is_file():
        raise FileNotFoundError("age identity file is unavailable")
    if identity.stat().st_mode & 0o077:
        raise ValueError("age identity file permissions must exclude group and other access")
    archive_path = directory / "backup.tar"
    _age([age, "--decrypt", "--identity", str(identity), "--output", str(archive_path), str(encrypted.resolve())], runner)
    if not archive_path.is_file() or archive_path.stat().st_size == 0:
        raise RuntimeError("age did not create a non-empty decrypted archive")
    dump = directory / MEMBERS[0]
    checksum = directory / MEMBERS[1]
    try:
        with tarfile.open(archive_path, "r:") as archive:
            members = []
            for member in archive:
                members.append(member)
                if len(members) > len(MEMBERS):
                    raise ValueError("decrypted backup archive contains too many members")
            names = [member.name for member in members]
            if sorted(names) != sorted(MEMBERS) or len(set(names)) != len(MEMBERS):
                raise ValueError("decrypted backup archive must contain exactly the dump and checksum sidecar")
            outputs = {MEMBERS[0]: dump, MEMBERS[1]: checksum}
            for member in members:
                if not member.isreg() or member.size < 0:
                    raise ValueError("decrypted backup archive contains an unsafe member")
                source = archive.extractfile(member)
                if source is None:
                    raise ValueError("decrypted backup archive member could not be read")
                output = outputs[member.name]
                with source, output.open("xb") as destination:
                    while chunk := source.read(1024 * 1024):
                        destination.write(chunk)
    except (tarfile.TarError, OSError) as exc:
        raise ValueError("decrypted backup archive is invalid") from exc
    return dump


def verify_encrypted_backup(
    encrypted: str | Path,
    *,
    identity_file: str | Path,
    age: str = "age",
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    encrypted_input = Path(encrypted)
    if encrypted_input.is_symlink():
        raise ValueError("encrypted backup must not be a symlink")
    bundle = encrypted_input.resolve()
    if not bundle.is_file() or bundle.stat().st_size == 0:
        raise ValueError("encrypted backup is missing or empty")
    with tempfile.TemporaryDirectory(prefix="worldos-verify-") as temp_dir:
        dump = _decrypt_bundle(bundle, Path(temp_dir), identity_file=identity_file, age=age, runner=runner)
        report = inspect_backup(dump)
    return {
        "format": "worldos_age_tar_v1",
        "ciphertext_sha256": _sha256(bundle),
        "ciphertext_size_bytes": bundle.stat().st_size,
        "plaintext_dump_sha256": report["sha256"],
        "verified": True,
        "verification_scope": "decrypted with supplied age identity; bundle integrity checked; origin and off-host retention not verified",
    }


def restore_encrypted_backup(
    encrypted: str | Path,
    target_url_env: str,
    *,
    identity_file: str | Path,
    age: str = "age",
    runner: Callable[..., Any] = subprocess.run,
    manifest: str | Path | None = None,
    signature: str | Path | None = None,
    allowed_signers: str | Path | None = None,
    principal: str | None = None,
    ssh_keygen: str = "ssh-keygen",
) -> dict[str, Any]:
    encrypted_input = Path(encrypted)
    if encrypted_input.is_symlink():
        raise ValueError("encrypted backup must not be a symlink")
    bundle = encrypted_input.resolve()
    signature_inputs = (manifest, signature, allowed_signers, principal)
    if any(value is not None for value in signature_inputs):
        if any(value is None for value in signature_inputs):
            raise ValueError("manifest, signature, allowed signers, and principal must be provided together")
        verify_encrypted_backup_signature(
            bundle, manifest, signature, allowed_signers, principal=principal,
            ssh_keygen=ssh_keygen,
        )
    with tempfile.TemporaryDirectory(prefix="worldos-restore-") as temp_dir:
        dump = _decrypt_bundle(bundle, Path(temp_dir), identity_file=identity_file, age=age, runner=runner)
        report = restore_backup(dump, target_url_env)
    return {"format": "worldos_age_tar_v1", "encrypted_sha256": _sha256(bundle),
            "signature_verified": bool(any(value is not None for value in signature_inputs)), **report}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="operation", required=True)
    encrypt = subparsers.add_parser("encrypt")
    encrypt.add_argument("--backup", type=Path, required=True)
    encrypt.add_argument("--destination", type=Path, required=True)
    encrypt.add_argument("--recipient", required=True)
    encrypt.add_argument("--age", default="age")
    verify = subparsers.add_parser("verify")
    verify.add_argument("--encrypted", type=Path, required=True)
    verify.add_argument("--identity-file", type=Path, required=True)
    verify.add_argument("--age", default="age")
    restore = subparsers.add_parser("restore")
    restore.add_argument("--encrypted", type=Path, required=True)
    restore.add_argument("--identity-file", type=Path, required=True)
    restore.add_argument("--target-url-env", required=True)
    restore.add_argument("--age", default="age")
    restore.add_argument("--manifest", type=Path)
    restore.add_argument("--signature", type=Path)
    restore.add_argument("--allowed-signers", type=Path)
    restore.add_argument("--principal")
    restore.add_argument("--ssh-keygen", default="ssh-keygen")
    sign = subparsers.add_parser("sign")
    sign.add_argument("--encrypted", type=Path, required=True)
    sign.add_argument("--manifest", type=Path, required=True)
    sign.add_argument("--signature", type=Path, required=True)
    sign.add_argument("--signing-key", type=Path, required=True)
    sign.add_argument("--principal", required=True)
    sign.add_argument("--ssh-keygen", default="ssh-keygen")
    verify_signature = subparsers.add_parser("verify-signature")
    verify_signature.add_argument("--encrypted", type=Path, required=True)
    verify_signature.add_argument("--manifest", type=Path, required=True)
    verify_signature.add_argument("--signature", type=Path, required=True)
    verify_signature.add_argument("--allowed-signers", type=Path, required=True)
    verify_signature.add_argument("--principal", required=True)
    verify_signature.add_argument("--ssh-keygen", default="ssh-keygen")
    args = parser.parse_args(argv)
    try:
        if args.operation == "encrypt":
            result = encrypt_backup(args.backup, args.destination, recipient=args.recipient, age=args.age)
        elif args.operation == "verify":
            result = verify_encrypted_backup(args.encrypted, identity_file=args.identity_file, age=args.age)
        elif args.operation == "restore":
            result = restore_encrypted_backup(args.encrypted, args.target_url_env,
                                              identity_file=args.identity_file, age=args.age,
                                              manifest=args.manifest, signature=args.signature,
                                              allowed_signers=args.allowed_signers,
                                              principal=args.principal, ssh_keygen=args.ssh_keygen)
        elif args.operation == "sign":
            result = sign_encrypted_backup(args.encrypted, args.manifest, args.signature,
                                           signing_key=args.signing_key, principal=args.principal,
                                           ssh_keygen=args.ssh_keygen)
        else:
            result = verify_encrypted_backup_signature(
                args.encrypted, args.manifest, args.signature, args.allowed_signers,
                principal=args.principal, ssh_keygen=args.ssh_keygen,
            )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"ERROR: protected PostgreSQL backup operation failed: {exc}", file=sys.stderr)
        return 1
    print(__import__("json").dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

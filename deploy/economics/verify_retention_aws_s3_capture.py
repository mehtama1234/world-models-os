#!/usr/bin/env python3
"""Offline consistency verification for an AWS S3 retention capture."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import evidence_bundle
import retention
from capture_retention_aws_s3 import CaptureError, recheck_capture, verify_capture


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--capture-dir", type=Path, required=True)
    parser.add_argument("--preparer-allowed-signers-sha256", required=True)
    parser.add_argument("--reviewer-allowed-signers-sha256", required=True)
    parser.add_argument("--report-out", type=Path,
                        help="optional private no-overwrite path for the deterministic verification report")
    parser.add_argument("--recheck-profile",
                        help="query AWS again under a separate CLI profile and write a second capture packet")
    parser.add_argument("--recheck-output-dir", type=Path,
                        help="new private directory for the independent AWS recheck capture")
    parser.add_argument("--region", help="AWS region for the independent profile's provider recheck")
    parser.add_argument("--aws-cli", default="aws")
    args = parser.parse_args(argv)
    try:
        if bool(args.recheck_profile) != bool(args.recheck_output_dir):
            raise CaptureError("--recheck-profile and --recheck-output-dir must be supplied together")
        if args.recheck_profile:
            report = recheck_capture(
                bundle_path=args.bundle, capture_dir=args.capture_dir,
                recheck_dir=args.recheck_output_dir,
                preparer_allowed_signers_sha256=args.preparer_allowed_signers_sha256,
                reviewer_allowed_signers_sha256=args.reviewer_allowed_signers_sha256,
                aws_cli=args.aws_cli, profile=args.recheck_profile, region=args.region,
            )
        else:
            report = verify_capture(
                bundle_path=args.bundle, capture_dir=args.capture_dir,
                preparer_allowed_signers_sha256=args.preparer_allowed_signers_sha256,
                reviewer_allowed_signers_sha256=args.reviewer_allowed_signers_sha256,
            )
        if args.report_out is not None:
            retention._write_private_exclusive(
                args.report_out,
                (json.dumps(report, sort_keys=True, indent=2, separators=(",", ": ")) + "\n").encode("utf-8"),
            )
    except (CaptureError, retention.RetentionError, evidence_bundle.BundleError, OSError) as exc:
        print(json.dumps({"decision": "NOT_RUN", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

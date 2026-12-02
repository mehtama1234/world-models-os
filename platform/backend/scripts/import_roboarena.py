"""Extract the pinned Berkeley or independent-site matched cohort. Import-only dependency: PyYAML."""
import argparse
import hashlib
import io
import json
import re
import subprocess
from pathlib import Path

import yaml

REVISION = "012901aa47d29f34ccfa8c9472587a97e52a3d62"
DATASET = "https://huggingface.co/datasets/RoboArena/DataDump_08-05-2025"
POLICIES = ["pi0_droid", "pi0_fast_droid"]
DESTINATION = re.compile(r"\b(?:into|in|inside|to)\s+(?:the\s+)?(?:\w+\s+)?(bowl|drawer|plate)$")
OUTPUT = Path(__file__).resolve().parents[1] / "app/data/roboarena_berkeley.json"


def extract(repo, external=False):
    git = ["git", "-C", str(repo)]
    tree = subprocess.check_output([*git, "ls-tree", "-r", REVISION]).decode()
    sources = []
    for line in tree.splitlines():
        ref, name = line.split("\t", 1)
        if re.fullmatch(r"evaluation_sessions/[^/]+/metadata\.yaml", name):
            sources.append((ref.split()[-1], name))
    blobs = subprocess.check_output(
        [*git, "cat-file", "--batch"],
        input="".join(oid + "\n" for oid, _ in sources).encode(),
    )
    stream = io.BytesIO(blobs)
    rows = []
    locations = set()
    for oid, name in sources:
        actual_oid, kind, size = stream.readline().split()
        assert actual_oid.decode() == oid and kind == b"blob"
        raw = stream.read(int(size))
        assert stream.read(1) == b"\n"
        session = yaml.safe_load(raw)
        location = session.get("evaluation_location")
        if not location or (not external and location != "Berkeley"):
            continue
        location = location.strip().casefold()
        if external and location in {"berkele", "berkeleu", "berkeleuy", "berkley", "betkeley"}:
            continue
        if external and location == "berkeley":
            continue
        if location in {"unversity of washington", "university of washginton"}:
            location = "university of washington"
        locations.add(location)
        if not session.get("language_instruction"):
            continue
        instruction = session["language_instruction"].lower().strip().rstrip(".")
        match = DESTINATION.search(instruction)
        if not match or not instruction.startswith(("put ", "pick ", "move ", "place ")):
            continue
        attempts = {}
        for slot, policy in session["policies"].items():
            key = policy["policy_name"]
            if key in POLICIES and policy.get("binary_success") in (0, 1):
                if key in attempts:
                    raise ValueError(f"Ambiguous policy identity in {name}")
                attempts[key] = {"slot": slot, "success": int(policy["binary_success"])}
        if set(attempts) == set(POLICIES):
            rows.append({
                **({"site": location} if external else {}),
                "session": name.split("/")[1], "instruction": session["language_instruction"],
                "condition": match[1], "start": session["session_creation_timestamp"],
                "end": session["session_completion_timestamp"], "attempts": attempts,
                "source_sha256": hashlib.sha256(raw).hexdigest(),
            })
    return {**({"sites": sorted(locations)} if external else {}), "dataset": DATASET, "revision": REVISION, "policies": POLICIES,
            "sessions": sorted(rows, key=lambda r: (r["start"], r["session"]))}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset_checkout", type=Path)
    parser.add_argument("--external-sites", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    cohort = extract(args.dataset_checkout, args.external_sites)
    if args.output is None:
        args.output = OUTPUT.with_name("roboarena_external.json") if args.external_sites else OUTPUT
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes((json.dumps(cohort, indent=2) + "\n").encode())
    print(f"{len(cohort['sessions'])} matched sessions")

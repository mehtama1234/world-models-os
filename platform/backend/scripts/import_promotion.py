"""Extract registered RoboArena matched pairs from metadata Git blobs only (requires PyYAML)."""
import argparse
import hashlib
import io
import json
import re
import subprocess
from collections import Counter
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path

import yaml

DATA = Path(__file__).resolve().parents[1] / "app/data"
REVISION = "1e7e7d092bf21eadec5816cc6603476cbe1eee10"
DATASET = "https://huggingface.co/datasets/RoboArena/DataDump_02-03-2026"
REGISTRATION = "f0260876e94df50513692d4ce6af175bf0b075df"
CUTOFF = datetime(2025, 8, 6, tzinfo=UTC)


def timestamp(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def metadata(repo):
    git = ["git", "-C", str(repo)]
    listing = subprocess.check_output([*git, "ls-tree", "-r", REVISION], text=True)
    sources = []
    for line in listing.splitlines():
        entry, path = line.split("\t", 1)
        if re.fullmatch(r"evaluation_sessions/[^/]+/metadata\.yaml", path):
            sources.append((entry.split()[-1], path.split("/")[1]))
    contents = io.BytesIO(subprocess.check_output([*git, "cat-file", "--batch"],
                          input="".join(oid + "\n" for oid, _ in sources).encode()))
    for oid, sid in sources:
        actual, kind, size = contents.readline().split()
        raw = contents.read(int(size))
        if actual.decode() != oid or kind != b"blob" or contents.read(1) != b"\n":
            raise ValueError(f"Invalid Git framing for {sid}")
        yield sid, raw


def extract(repo):
    excluded = {s["session"] for name in ("roboarena_berkeley.json", "roboarena_external.json")
                for s in json.loads((DATA / name).read_bytes())["sessions"]}
    counts, frequencies = Counter(), Counter()
    candidates = []
    for sid, raw in metadata(repo):
        counts["metadata_files"] += 1
        if sid in excluded:
            counts["prior_study"] += 1
            continue
        item = yaml.safe_load(raw)
        start = timestamp(item.get("session_creation_timestamp"))
        end = timestamp(item.get("session_completion_timestamp"))
        if not start or not end or end < start:
            counts["invalid_times"] += 1
            continue
        if start < CUTOFF:
            counts["before_cutoff"] += 1
            continue
        site = " ".join(str(item.get("evaluation_location") or "").casefold().split())
        instruction = " ".join(str(item.get("language_instruction") or "").split())
        if not site or not re.match(r"^(?:put|pick|place|move)\b", instruction, re.I):
            counts["outside_task_or_site"] += 1
            continue
        slots = item.get("policies") or {}
        names = Counter(p.get("policy_name") for p in slots.values() if p.get("policy_name"))
        unique = sorted(name for name, n in names.items() if n == 1)
        if len(unique) < 2:
            counts["fewer_than_two_unique_policies"] += 1
            continue
        frequencies.update(combinations(unique, 2))
        candidates.append((sid, site, instruction, start, end, slots, unique, hashlib.sha256(raw).hexdigest()))
    if not frequencies:
        raise ValueError(f"No eligible policy pairs: {counts}")
    policies = min(frequencies, key=lambda pair: (-frequencies[pair], pair))
    rows = []
    for sid, site, instruction, start, end, slots, names, sha in candidates:
        if not all(p in names for p in policies):
            counts["other_policy_pair"] += 1
            continue
        attempts = {p["policy_name"]: {"slot": slot, "success": int(p["binary_success"])}
                    for slot, p in slots.items() if p.get("policy_name") in policies
                    and p.get("binary_success") in (0, 1)}
        if len(attempts) != 2:
            counts["missing_binary_score"] += 1
            continue
        matches = re.findall(r"\b(bowl|drawer|plate|bin|box|cup)\b", instruction.casefold())
        rows.append({"session": sid, "site": site, "start": start.isoformat(), "end": end.isoformat(),
                     "instruction": instruction, "condition": matches[-1] if matches else "other",
                     "attempts": attempts, "source_sha256": sha})
    counts["matched"] = len(rows)
    assert counts.total() == 2 * counts["metadata_files"]
    return {"dataset": DATASET, "revision": REVISION, "registration": REGISTRATION,
            "policies": policies, "coverage": dict(counts), "pair_frequencies": [
                {"policies": pair, "sessions": n} for pair, n in sorted(frequencies.items())],
            "sessions": sorted(rows, key=lambda r: (r["start"], r["session"]))}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("--output", type=Path, default=DATA / "roboarena_promotion.json")
    args = parser.parse_args()
    result = extract(args.checkout)
    args.output.write_bytes((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode())
    print(result["policies"], result["coverage"])

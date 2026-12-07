"""Replayable, domain-separated field-frame sampling for pilot studies."""
from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

SHA256 = re.compile(r"^[0-9a-f]{64}$")
ALGORITHM = "sha256-ranked-frame-v1"
DOMAIN = b"worldos-pilot-field-sample-v1\0"


def sample_indices(seed_hex: str, protocol_sha256: str, batch_index: int,
                   frame: Sequence[str], sample_size: int) -> list[int]:
    """Return indices in deterministic pseudorandom rank order.

    This makes a saved draw reproducible. It does not prove that the recorded
    seed was disclosed only after an externally governed frame was frozen.
    """
    if not isinstance(seed_hex, str) or not re.fullmatch(r"[0-9a-f]{64}", seed_hex):
        raise ValueError("pilot sampling seed must be 32 bytes encoded as lowercase hex")
    if not isinstance(protocol_sha256, str) or not SHA256.fullmatch(protocol_sha256):
        raise ValueError("pilot protocol digest must be lowercase SHA-256")
    if type(batch_index) is not int or not 0 <= batch_index <= 0xFFFFFFFF:
        raise ValueError("pilot batch index must be an unsigned 32-bit integer")
    if not isinstance(frame, Sequence) or isinstance(frame, (str, bytes)) or not frame:
        raise ValueError("pilot frame must be a non-empty sequence")
    if type(sample_size) is not int or not 1 <= sample_size <= len(frame):
        raise ValueError("pilot sample size must fit its frame")
    if any(not isinstance(ref, str) or not ref for ref in frame) or len(set(frame)) != len(frame):
        raise ValueError("pilot frame must contain unique non-empty references")
    seed = bytes.fromhex(seed_hex)
    protocol = bytes.fromhex(protocol_sha256)
    ranked = []
    for index, ref in enumerate(frame):
        ref_bytes = ref.encode("utf-8")
        material = (DOMAIN + protocol + batch_index.to_bytes(4, "big") +
                    len(frame).to_bytes(4, "big") + index.to_bytes(4, "big") +
                    len(ref_bytes).to_bytes(4, "big") + ref_bytes)
        ranked.append((hashlib.sha256(seed + material).digest(), index))
    return [index for _, index in sorted(ranked)[:sample_size]]

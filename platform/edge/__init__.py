"""WorldOS standalone Hardware-in-the-Loop edge agent package.

Provides zero-dependency (Python 3.12 stdlib only) local safety shielding,
metadata-only episode SHA-256 hashing, and crash-safe offline JSONL spooling
for Jetson, ROS2, SO-101, and Isaac Lab robot hosts.
"""

from .agent import (
    MAX_EPISODE_BYTES,
    EdgeAgent,
    hash_local_episode_file,
    local_aa203_shield,
    main,
)

__all__ = [
    "EdgeAgent",
    "MAX_EPISODE_BYTES",
    "hash_local_episode_file",
    "local_aa203_shield",
    "main",
]

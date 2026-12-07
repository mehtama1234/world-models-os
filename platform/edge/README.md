# `worldos-edge-agent` — Standalone Hardware-in-the-Loop Edge Daemon

`platform/edge/agent.py` is a **zero-dependency** (Python 3.12 standard library only) edge daemon designed to run directly on robot compute hosts (NVIDIA Jetson, industrial IPCs, SO-101 arms, ROS2 nodes, or Isaac Lab workstations) without installing FastAPI, Pydantic, PyTorch, or any external packages.

## Core Guarantees

1. **Real-Time Local Safety Shield (`local_aa203_shield`)**
   - Executes strictly in-process with **zero network calls** (sub-millisecond latency).
   - Clamps `proposed_action` to `[-safe_limit, safe_limit]` and flags `shield_intervened`.
   - Immediately commands `safe_stop: True` (`applied_action = 0.0`) whenever `latency_ms > sla_ms` (default `190.0 ms`) or if inputs are non-finite.

2. **Metadata-Only Local Episode Hashing (`hash_local_episode_file`)**
   - Streams local episode recordings (`.mp4`, `.mcap`, `.hdf5`, `.parquet`, etc.) in **64 KiB chunks** and rejects symlinks or files larger than **512 MiB**.
   - Emits only `{file_name, source_sha256, byte_size, source_hash_status: "OPERATOR_SUPPLIED_UNVERIFIED", raw_bytes_uploaded: false}`.
   - **Privacy & Integrity Notice:** Local hashing **never uploads raw video or episode bytes** to the WorldOS control plane, and a local SHA-256 digest **does not itself authenticate physical outcomes** (it records an operator-supplied file digest only; physical verification requires an independent verification receipt / review).

3. **Crash-Safe Offline Spooling (`EdgeAgent`)**
   - `record_episode_manifest()` submits metadata-only manifests to `POST /api/v1/episodes`.
   - `emit_site_telemetry()` submits site health ticks to `POST /api/v1/fleet/deployments/{deployment_id}/telemetry`.
   - If the WAN link drops or the control plane is unreachable, entries are atomically appended (`O_APPEND` + `fsync`) to a local JSONL spool (`spool_path`) and replayed in FIFO order via `flush_spool()` once connectivity returns.

---

## CLI Usage

```bash
# 1. Hash a local episode recording on the robot host (metadata-only, never uploads raw bytes)
python3 platform/edge/agent.py --hash-file /var/lib/robot/episodes/so101_ep042.mcap

# 2. Replay buffered offline manifests and telemetry after a WAN outage
export WORLDOS_API_URL="https://worldos.example.internal"
export WORLDOS_SITE="austin-fab-01"
export WORLDOS_CELL="so101-cell-03"
export WORLDOS_BEARER_TOKEN="<edge-token>"

python3 platform/edge/agent.py --flush-spool /var/spool/worldos/edge_spool.jsonl
```

---

## Integration Examples (SO-101 / ROS2 / Isaac Lab)

### Real-Time Control Loop (SO-101 / ROS2 Node)

```python
from pathlib import Path
# With PYTHONPATH=platform (or copying platform/edge/ onto the robot host):
from edge.agent import EdgeAgent, local_aa203_shield

# Inside your 50 Hz / 100 Hz control tick (strictly local, zero HTTP):
decision = local_aa203_shield(
    proposed_action=policy_cmd,
    safe_limit=2.0,
    latency_ms=measured_inference_ms,
    sla_ms=190.0,
)
if decision["safe_stop"]:
    send_robot_velocity(0.0)
else:
    send_robot_velocity(decision["applied_action"])
```

### Post-Episode Manifest & Fleet Telemetry (ROS2 / Isaac Lab)

```python
agent = EdgeAgent(
    api_base_url="http://127.0.0.1:8000",
    spool_path=Path("/var/spool/worldos/edge_spool.jsonl"),
    site="austin-fab-01",
    cell="isaac-cell-02",
    bearer_token=None,  # or load from environment
)

# Metadata-only episode registration (spools automatically if offline)
manifest_result = agent.record_episode_manifest(
    Path("/var/lib/robot/episodes/ep_001.mcap"),
    policy_revision="pol-v6.2",
    task_family="bin_picking",
)

# Fleet telemetry tick (spools automatically if offline)
telemetry_result = agent.emit_site_telemetry(
    deployment_id="dep_abc123",
    telemetry={
        "latency_ms": 84.5,
        "shield_intervened_count": 1,
        "total_ticks": 100,
        "setup_shift": 0.02,
        "dynamics_shift": 0.01,
        "task_family": "bin_picking",
    },
)

# Periodically drain the offline spool on a background timer or cron job
summary = agent.flush_spool()
```

---

## Verification

Run the standalone unit test suite (no server or GPU required):

```bash
.venv/bin/python -m unittest discover -s platform/edge -p "test_*.py" -v
# or directly:
.venv/bin/python platform/edge/test_edge_agent.py -v
```

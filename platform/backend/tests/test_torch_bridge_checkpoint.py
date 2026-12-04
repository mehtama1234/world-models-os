"""Optional integration check for a caller-supplied real Cosmo checkpoint.

With COSMO_CHECKPOINT_DIR set and the gpu-dino extra installed, synthetic inputs
exercise inference and compare the bridge's preprocessing/sampling to the upstream
run_so101.py reference path. This is an execution-parity check, not a task benchmark.
"""

import os
from pathlib import Path

import pytest


@pytest.mark.skipif(not os.getenv("COSMO_CHECKPOINT_DIR"), reason="requires an explicit local checkpoint")
def test_checkpoint_action_matches_upstream_reference_path():
    import numpy as np
    import torch

    from app.engines.torch_cosmo_bridge import TorchCosmoSmallWAMBridge

    torch.set_num_threads(min(4, torch.get_num_threads()))
    checkpoint_dir = Path(os.environ["COSMO_CHECKPOINT_DIR"])
    bridge = TorchCosmoSmallWAMBridge(str(checkpoint_dir), device="cpu", ddim_steps=10)
    loaded = bridge._load()
    config, stats = loaded["config"], loaded["stats"]
    model_config, vae = config["model"], loaded["vae"]
    history_len = int(model_config["history_len"])
    action_dim = int(model_config["no_actions"])
    image_size = int(vae.image_size)
    proprio_dim = int(model_config["obs_len"])
    instruction = next(iter(stats["instructions"]))
    torch_runtime = loaded["torch"]
    device = loaded["device"]
    zero_case = (
        np.zeros((history_len, image_size, image_size, 3), dtype=np.uint8),
        np.zeros((history_len - 1, action_dim), dtype=np.float32),
        np.zeros(proprio_dim, dtype=np.float32),
        0,
    )
    rng = np.random.default_rng(20261204)
    varied_frames = rng.integers(
        0, 256, size=(history_len, image_size, image_size, 3), dtype=np.uint8,
    )
    action_mean = stats["action_mean"].cpu().numpy()
    action_std = stats["action_std"].cpu().numpy()
    offsets = np.linspace(-0.2, 0.2, history_len - 1, dtype=np.float32)[:, None]
    varied_past = (action_mean[None] + offsets * action_std[None]).astype(np.float32)
    varied_state = (
        stats["proprio_mean"].cpu().numpy()
        + np.linspace(-0.15, 0.15, proprio_dim, dtype=np.float32)
        * stats["proprio_std"].cpu().numpy()
    ).astype(np.float32)
    varied_case = (varied_frames, varied_past, varied_state, 7)

    for frame_array, past_array, state_array, seed in (zero_case, varied_case):
        payload = {
            "instruction": instruction,
            "frames": frame_array.tolist(),
            "past_actions": past_array.tolist(),
            "state": state_array.tolist(),
            "seed": seed,
        }
        bridged = bridge.invoke("action", payload)

        with torch_runtime.inference_mode():
            frames = torch_runtime.from_numpy(frame_array)
            images = frames.permute(0, 3, 1, 2).float().to(device) / 255.0
            history = (
                loaded["vae"].encoder(images)[0] - stats["latent"][0].to(device)
            ) / stats["latent"][1].to(device)
            past = torch_runtime.from_numpy(past_array).to(device)
            past = (past - stats["action_mean"].to(device)) / stats["action_std"].to(device)
            state = torch_runtime.from_numpy(state_array).to(device)
            state = (state - stats["proprio_mean"].to(device)) / stats["proprio_std"].to(device)
            text = (
                (stats["instructions"][instruction] - stats["text_mean"]) / stats["text_scale"]
            ).to(device)[None]
            dino = loaded["dino"](frames[-1:]).to(device) if loaded["dino"] else None
            alpha_bars = torch_runtime.cumprod(
                1 - loaded["checkpoint"]["betas"].to(device), dim=0
            )
            actions = loaded["sampler"](
                loaded["model"],
                (1,) + tuple(history.shape[1:]),
                (1, int(model_config["action_chunk"]), action_dim),
                proprio_dim,
                alpha_bars,
                10,
                "policy",
                text,
                history[None],
                past[None],
                state[None],
                generator=torch_runtime.Generator(device=device).manual_seed(seed),
                dino=dino,
            )[1][0]
            reference = (
                actions * stats["action_std"].to(device) + stats["action_mean"].to(device)
            ).cpu().numpy()

        assert bridged["checkpoint_backed"] is True
        assert bridged["device"] == "cpu"
        assert len(bridged["checkpoint_sha256"]) == 64
        assert np.allclose(bridged["actions"], reference, atol=1e-6, rtol=0)

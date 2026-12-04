"""Lazy, checkpoint-backed PyTorch inference for the pinned Cosmo WAM.

Weights and source code are deliberately optional. The bridge is activated only when a
caller explicitly configures a checkpoint directory and requests this adapter.
"""

from __future__ import annotations

import importlib.util
import hashlib
import time
from pathlib import Path
from typing import Any


class TorchCosmoSmallWAMBridge:
    def __init__(self, checkpoint_dir: str, *, device: str = "auto", ddim_steps: int = 10) -> None:
        self.checkpoint_dir = Path(checkpoint_dir).expanduser().resolve()
        self.requested_device = device
        self.ddim_steps = max(1, int(ddim_steps))
        self.name = "Cosmo_Small_WAM_PyTorch"
        self.revision = "cosmo-small-wam-pytorch-unloaded"
        self.operations = frozenset(("action",))
        self.checkpoint_loaded = False
        self._loaded: dict[str, Any] | None = None

    @staticmethod
    def _load_module(name: str, path: Path):
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Could not load pinned model source: {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _load(self):
        if self._loaded is not None:
            return self._loaded
        try:
            import torch
        except ImportError as exc:
            raise RuntimeError("Install the optional backend extra with `pip install '.[gpu]'`.") from exc

        wam_path, vae_path = self.checkpoint_dir / "wam.pt", self.checkpoint_dir / "vae.pt"
        if not wam_path.is_file() or not vae_path.is_file():
            raise RuntimeError("COSMO_CHECKPOINT_DIR must contain both wam.pt and vae.pt exports.")
        device = ("cuda" if torch.cuda.is_available() else "cpu") if self.requested_device == "auto" else self.requested_device
        if device.startswith("cuda") and not torch.cuda.is_available():
            raise RuntimeError("A CUDA device was requested, but CUDA is unavailable.")

        root = Path(__file__).resolve().parents[4]
        source = root / "papers" / "sources" / "cosmo-small-wam"
        wam_source = self._load_module("worldos_cosmo_wam_source", source / "wam.py")
        vae_source = self._load_module("worldos_cosmo_vae_source", source / "vae_model.py")
        checkpoint = torch.load(wam_path, map_location=device, weights_only=True)
        vae_checkpoint = torch.load(vae_path, map_location=device, weights_only=True)
        if not {"config", "stats", "model_state_dict", "betas"} <= checkpoint.keys():
            raise RuntimeError("wam.pt is not a supported exported World-Action Model checkpoint.")
        if not {"config", "model_state_dict"} <= vae_checkpoint.keys():
            raise RuntimeError("vae.pt is not a supported exported VAE checkpoint.")
        checkpoint_sha256 = hashlib.sha256(
            (self._sha256(wam_path) + self._sha256(vae_path)).encode("ascii")
        ).hexdigest()
        config = checkpoint["config"]
        stats = checkpoint["stats"]
        model = wam_source.WAMDiT.from_config(config["model"]).to(device).eval()
        model.load_state_dict(checkpoint["model_state_dict"], strict=True)
        vae = vae_source.build_vae(vae_checkpoint["config"]["model"]).to(device).eval()
        vae.load_state_dict(vae_checkpoint["model_state_dict"], strict=True)
        vae.image_size = int(vae_checkpoint["config"]["model"]["image_size"])

        dino = None
        dino_model = config["model"].get("dino_model")
        if dino_model:
            dino_source = self._load_module("worldos_cosmo_dino_source", source / "dino.py")
            dino = dino_source.DinoEncoder(dino_model, device)
        self.revision = f"cosmo-small-wam-pytorch-{checkpoint_sha256}-{device}"
        self.checkpoint_loaded = True
        self._loaded = {
            "torch": torch,
            "device": device,
            "model": model,
            "vae": vae,
            "sampler": wam_source.wam_sample,
            "checkpoint": checkpoint,
            "stats": stats,
            "config": config,
            "dino": dino,
            "checkpoint_sha256": checkpoint_sha256,
        }
        return self._loaded

    def invoke(self, operation: str, payload: dict) -> dict:
        if operation != "action":
            raise ValueError("The PyTorch bridge supports action inference only.")
        runtime = self._load()
        torch = runtime["torch"]
        device = runtime["device"]
        config, stats = runtime["config"], runtime["stats"]
        model, vae = runtime["model"], runtime["vae"]
        settings = config["train"]
        if not settings.get("relative_actions"):
            raise ValueError("Checkpoint must be trained with relative actions for safe bridging.")
        prompt = payload.get("instruction")
        if not prompt or prompt not in stats.get("instructions", {}):
            raise ValueError("instruction must match one of the checkpoint's saved instructions.")

        frame_values = payload.get("frames")
        if not isinstance(frame_values, list) or len(frame_values) != int(config["model"]["history_len"]):
            raise ValueError("frames must contain exactly the checkpoint history_len RGB frames.")
        frame_numbers = torch.as_tensor(frame_values, dtype=torch.float32, device="cpu")
        expected_size = int(vae.image_size)
        if frame_numbers.ndim != 4 or tuple(frame_numbers.shape[1:]) != (expected_size, expected_size, 3):
            raise ValueError(f"frames must have shape [history_len, {expected_size}, {expected_size}, 3].")
        if not torch.isfinite(frame_numbers).all() or torch.any(frame_numbers < 0) or torch.any(frame_numbers > 255):
            raise ValueError("frames must contain finite RGB values between 0 and 255.")
        frames = frame_numbers.to(torch.uint8)

        model_config = config["model"]
        action_mean = stats["action_mean"].to(device)
        action_std = stats["action_std"].to(device)
        state = torch.as_tensor(payload.get("state"), dtype=torch.float32, device=device)
        if tuple(state.shape) != tuple(stats["proprio_mean"].shape):
            raise ValueError("state shape does not match the checkpoint proprioception statistics.")
        past_values = payload.get("past_actions")
        history_len = int(model_config["history_len"])
        action_dim = int(model_config["no_actions"])
        if not isinstance(past_values, list) or len(past_values) != history_len - 1:
            raise ValueError("past_actions must contain exactly history_len - 1 action vectors.")
        past = torch.as_tensor(past_values, dtype=torch.float32, device=device)
        if tuple(past.shape) != (history_len - 1, action_dim):
            raise ValueError("past_actions shape does not match the checkpoint.")
        if not torch.isfinite(state).all():
            raise ValueError("state must contain only finite values.")
        if not torch.isfinite(past).all():
            raise ValueError("past_actions must contain only finite values.")

        started = time.perf_counter()
        with torch.inference_mode():
            images = frames.to(device).permute(0, 3, 1, 2).float() / 255.0
            history = (vae.encoder(images)[0] - stats["latent"][0].to(device)) / stats["latent"][1].to(device)
            past = (past - action_mean) / action_std
            normalized_state = (state - stats["proprio_mean"].to(device)) / stats["proprio_std"].to(device)
            instruction = (stats["instructions"][prompt] - stats["text_mean"]) / stats["text_scale"]
            text = instruction.to(device)[None]
            dino = runtime["dino"](frames[-1:]).to(device) if runtime["dino"] else None
            alpha_bars = torch.cumprod(1 - runtime["checkpoint"]["betas"].to(device), dim=0)
            action_chunk = int(model_config["action_chunk"])
            predicted = runtime["sampler"](
                model,
                (1,) + tuple(history.shape[1:]),
                (1, action_chunk, action_dim),
                int(normalized_state.shape[0]),
                alpha_bars,
                self.ddim_steps,
                "policy",
                text,
                history[None],
                past[None],
                normalized_state[None],
                generator=torch.Generator(device=device).manual_seed(int(payload.get("seed", 0))),
                dino=dino,
            )[1][0]
            actions = predicted * action_std + action_mean
            if tuple(actions.shape) != (action_chunk, action_dim):
                raise RuntimeError("PyTorch checkpoint returned an unexpected action chunk shape.")
            if not torch.isfinite(actions).all():
                raise RuntimeError("PyTorch checkpoint produced non-finite actions.")
        return {
            "actions": actions.cpu().tolist(),
            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
            "revision": self.revision,
            "checkpoint_sha256": runtime["checkpoint_sha256"],
            "checkpoint_backed": True,
            "device": device,
        }

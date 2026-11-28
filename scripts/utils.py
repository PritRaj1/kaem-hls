from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import torch
from hydra import compose, initialize

SEED = 1234
RUN_DIR = Path("data/kaem_celeb_a").resolve()
IMG_DIR = Path("images").resolve()
WEIGHT_DIR = RUN_DIR / "flax_weights"
LUT_PATH = RUN_DIR / "inv_cdf_lut.npy"
ALPHA_PATH = RUN_DIR / "mixture_alpha.npy"
QAT_CKPT = RUN_DIR / "quant_gen_qat.pt"

with initialize(config_path="../data/kaem_celeb_a"):
    config = compose(config_name="config_copy")


def plot_sample(reference: np.ndarray, quantized: np.ndarray, title: str, path: Path) -> None:
    if reference.ndim != 4:
        raise RuntimeError(f"Expected NHWC output, got shape {reference.shape}")

    ref_img = np.clip((reference[0].transpose(1, 2, 0) + 1.0) / 2.0, 0.0, 1.0)
    int_img = np.clip((quantized[0].transpose(1, 2, 0) + 1.0) / 2.0, 0.0, 1.0)
    err = np.abs(reference[0] - quantized[0]).mean(axis=0)

    fig, axes = plt.subplots(1, 3, figsize=(15, 5))
    axes[0].imshow(ref_img)
    axes[0].set_title("Float / Reference")
    axes[0].axis("off")

    axes[1].imshow(int_img)
    axes[1].set_title(title)
    axes[1].axis("off")

    im = axes[2].imshow(err, cmap="hot", vmin=0.0, vmax=max(float(err.max()), 1e-8))
    axes[2].set_title("Abs error")
    axes[2].axis("off")

    fig.colorbar(im, ax=axes[2], fraction=0.046, pad=0.04)
    fig.suptitle("8-bit weights / 8-bit acts / 8-bit Hardtanh")
    fig.tight_layout()
    fig.savefig(path, dpi=200, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved plot: {path}")


def _load_prior() -> tuple[np.ndarray, np.ndarray]:
    lut = np.load(LUT_PATH).astype(np.float32)
    alpha = np.load(ALPHA_PATH).astype(np.float32)
    return lut, alpha


def _alpha_prob(alpha: np.ndarray) -> np.ndarray:
    ap = np.exp(alpha - np.max(alpha, axis=0, keepdims=True))
    ap /= np.sum(ap, axis=0, keepdims=True)
    return ap


def sample_batch_float(
    lut: np.ndarray,
    alpha: np.ndarray,
    batch_size: int,
    rng: np.random.Generator,
) -> torch.Tensor:
    Q, P, L = lut.shape
    ap = _alpha_prob(alpha)
    z_batch = []
    for _ in range(batch_size):
        q_idx = [int(rng.choice(Q, p=ap[:, i])) for i in range(P)]
        u_q15 = rng.integers(0, 32768, size=P, dtype=np.int64)
        idx = (u_q15 * (L - 1)) >> 15
        z_batch.append(lut[q_idx, np.arange(P), idx])

    z = np.asarray(z_batch, dtype=np.float32).reshape(batch_size, P, 1, 1)
    return torch.from_numpy(z)


def sample_batch_hw(
    lut: np.ndarray,
    alpha: np.ndarray,
    scale: float,
    batch_size: int,
    rng: np.random.Generator,
) -> torch.Tensor:
    """z = round(lut/scale).clip * scale"""
    Q, P, L = lut.shape
    ap = _alpha_prob(alpha)
    z_batch = []
    for _ in range(batch_size):
        q_idx = [int(rng.choice(Q, p=ap[:, i])) for i in range(P)]
        u_q15 = rng.integers(0, 32768, size=P, dtype=np.int64)
        idx = (u_q15 * (L - 1)) >> 15
        z_f = lut[q_idx, np.arange(P), idx]
        z_i8 = np.clip(np.round(z_f / scale), -128, 127).astype(np.int8)
        z_batch.append(z_i8.astype(np.float32) * np.float32(scale))

    z = np.asarray(z_batch, dtype=np.float32).reshape(batch_size, P, 1, 1)
    return torch.from_numpy(z)

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

from fpga.utils import (
    DEFAULT_BAUD,
    IMG_DIR,
    N_BYTES,
    P,
    decode_frame,
    float_to_q15,
    read_uart,
    start_sampler,
)


def save_frame(data: bytes, out_png: Path) -> np.ndarray:
    x = np.frombuffer(data, dtype="<f4").astype(np.float32)
    print(
        "float",
        x.shape,
        "min/max",
        float(x.min()),
        float(x.max()),
        "mean",
        float(x.mean()),
        "unique",
        len(np.unique(x)),
    )
    img = decode_frame(data)
    print("shape", img.shape)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    plt.figure(figsize=(7, 7))
    plt.imshow(img)
    plt.title("UART out frame")
    plt.axis("off")
    plt.tight_layout()
    plt.savefig(out_png, dpi=150)
    plt.close()
    print("wrote", out_png)
    return img


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--port", default="/dev/ttyUSB0")
    p.add_argument("--baud", type=int, default=DEFAULT_BAUD)
    p.add_argument("--q", type=int, default=0)
    p.add_argument("--seed", type=int, default=None, help="RNG seed for u ~ U(0,1)")
    p.add_argument(
        "--u-const",
        type=float,
        default=None,
        help="If set, use this constant u in [0,1] for all dims (debug)",
    )
    p.add_argument("--timeout", type=float, default=90.0)
    p.add_argument("--wait-ms", type=int, default=15000)
    p.add_argument("--out", type=Path, default=IMG_DIR / "uart_frame.png")
    args = p.parse_args()

    rng = np.random.default_rng(args.seed)
    if args.u_const is not None:
        u = np.full(P, float(args.u_const), dtype=np.float64)
    else:
        u = rng.random(P, dtype=np.float64)

    u_q15 = float_to_q15(u)
    print("u_q15[:8]", u_q15[:8].tolist())

    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(read_uart, args.port, args.baud, N_BYTES, args.timeout)
        print(f"listening on {args.port} @ {args.baud} for {N_BYTES} bytes...")
        print(f"starting sampler q={args.q}...")
        start_sampler(args.q, u_q15, wait_ms=args.wait_ms)
        data = fut.result(timeout=args.timeout + 5)

    print("UART got", len(data), "bytes")
    save_frame(data, args.out)


if __name__ == "__main__":
    main()

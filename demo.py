from __future__ import annotations

import argparse
import time
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.widgets import Button, Slider

from fpga.fpga_client import FpgaConfig, generate
from fpga.utils import P, Q

ROOT = Path(__file__).resolve().parent


def main() -> None:
    ap = argparse.ArgumentParser(description="KAEM on FPGA - image steering demo")
    ap.add_argument("--port", default="/dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=921600)
    ap.add_argument("--timeout", type=float, default=90.0)
    ap.add_argument("--wait-ms", type=int, default=5000)
    ap.add_argument("--q0", type=int, default=0)
    ap.add_argument("--p0", type=int, default=0)
    ap.add_argument("--seed", type=int, default=None, help="RNG seed for initial u_vec")
    args = ap.parse_args()

    cfg = FpgaConfig(
        port=args.port,
        baud=args.baud,
        timeout=args.timeout,
        wait_ms=args.wait_ms,
    )

    rng = np.random.default_rng(args.seed)
    state = {
        "q": int(np.clip(args.q0, 0, Q - 1)),
        "p": int(np.clip(args.p0, 0, P - 1)),
        "u_vec": rng.random(P).astype(np.float64),
        "busy": False,
        "img": np.zeros((64, 64, 3), dtype=np.float32),
    }

    fig, ax = plt.subplots(figsize=(6.5, 7.0))
    plt.subplots_adjust(left=0.12, right=0.95, top=0.90, bottom=0.32)
    im = ax.imshow(state["img"], vmin=0.0, vmax=1.0, interpolation="nearest")
    ax.axis("off")
    status = fig.text(0.5, 0.93, "Idle: press Generate or move slider", ha="center", fontsize=10)

    ax_q = fig.add_axes([0.15, 0.22, 0.70, 0.03])
    ax_p = fig.add_axes([0.15, 0.17, 0.70, 0.03])
    ax_u = fig.add_axes([0.15, 0.12, 0.70, 0.03])
    ax_btn = fig.add_axes([0.35, 0.04, 0.30, 0.05])

    s_q = Slider(ax_q, "q", 0, Q - 1, valinit=state["q"], valstep=1)
    s_p = Slider(ax_p, "p (dim)", 0, P - 1, valinit=state["p"], valstep=1)
    s_u = Slider(ax_u, "u[p]", 0.0, 1.0, valinit=float(state["u_vec"][state["p"]]))
    b_go = Button(ax_btn, "Generate")

    def refresh_title_latency(dt: float | None = None, err: str | None = None) -> None:
        if err:
            status.set_text(err)
        elif dt is None:
            status.set_text(
                f"q={state['q']}  p={state['p']}  u={state['u_vec'][state['p']]:.3f}  |  idle"
            )
        else:
            status.set_text(
                f"q={state['q']}  p={state['p']}  u={state['u_vec'][state['p']]:.3f}  |  "
                f"{dt:.2f}s host RTT @ {cfg.baud} baud"
            )
        fig.canvas.draw_idle()

    def run_once(_event=None) -> None:
        if state["busy"]:
            return

        state["busy"] = True
        status.set_text("Running on FPGA...")
        fig.canvas.draw_idle()
        fig.canvas.flush_events()

        state["q"] = int(s_q.val)
        state["p"] = int(s_p.val)
        state["u_vec"][state["p"]] = float(s_u.val)

        t0 = time.perf_counter()
        try:
            img = generate(state["q"], state["u_vec"], cfg=cfg)
            dt = time.perf_counter() - t0
            print(
                "img",
                img.shape,
                "min/max",
                float(img.min()),
                float(img.max()),
                "mean",
                float(img.mean()),
                flush=True,
            )

            state["img"] = img
            im.set_data(img)
            im.set_clim(0.0, 1.0)
            fig.canvas.draw()
            fig.canvas.flush_events()
            refresh_title_latency(dt)

        except (RuntimeError, ValueError, OSError, TimeoutError) as e:
            refresh_title_latency(err=f"Error: {e}")

        finally:
            state["busy"] = False

    def on_p(val: float) -> None:
        state["u_vec"][state["p"]] = float(s_u.val)
        state["p"] = int(val)
        s_u.set_val(float(state["u_vec"][state["p"]]))
        refresh_title_latency()

    def on_u(val: float) -> None:
        state["u_vec"][state["p"]] = float(val)
        refresh_title_latency()

    def on_q(val: float) -> None:
        state["q"] = int(val)
        refresh_title_latency()

    s_q.on_changed(on_q)
    s_p.on_changed(on_p)
    s_u.on_changed(on_u)
    b_go.on_clicked(run_once)

    run_once()
    plt.show()


if __name__ == "__main__":
    main()

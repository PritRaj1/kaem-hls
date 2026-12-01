from __future__ import annotations

import argparse
import atexit
import time

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.widgets import Slider

from fpga.fpga_client import P, Q, FpgaConfig, close_session, generate


def main() -> None:
    ap = argparse.ArgumentParser(description="KAEM on FPGA")
    ap.add_argument("--port", default="/dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=921600)
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--poll-ms", type=int, default=2000)
    ap.add_argument("--q0", type=int, default=0)
    ap.add_argument("--p0", type=int, default=0)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--debounce-ms", type=int, default=250)
    args = ap.parse_args()

    cfg = FpgaConfig(
        port=args.port,
        baud=args.baud,
        timeout=args.timeout,
        poll_ms=args.poll_ms,
    )
    atexit.register(close_session)

    rng = np.random.default_rng(args.seed)
    state = {
        "q": int(np.clip(args.q0, 0, Q - 1)),
        "p": int(np.clip(args.p0, 0, P - 1)),
        "u_vec": rng.random(P).astype(np.float64),
        "busy": False,
        "img": np.zeros((64, 64, 3), dtype=np.float32),
        "timer": None,
    }

    fig, ax = plt.subplots(figsize=(6.5, 7.0))
    plt.subplots_adjust(left=0.12, right=0.95, top=0.90, bottom=0.28)
    im = ax.imshow(state["img"], vmin=0.0, vmax=1.0, interpolation="nearest")
    ax.axis("off")
    status = fig.text(0.5, 0.93, "Opening FPGA…", ha="center", fontsize=10)

    ax_q = fig.add_axes([0.15, 0.16, 0.70, 0.03])
    ax_p = fig.add_axes([0.15, 0.11, 0.70, 0.03])
    ax_u = fig.add_axes([0.15, 0.06, 0.70, 0.03])
    s_q = Slider(ax_q, "q", 0, Q - 1, valinit=state["q"], valstep=1)
    s_p = Slider(ax_p, "p (dim)", 0, P - 1, valinit=state["p"], valstep=1)
    s_u = Slider(ax_u, "u[p]", 0.0, 1.0, valinit=float(state["u_vec"][state["p"]]))

    def set_status(msg: str) -> None:
        status.set_text(msg)
        fig.canvas.draw_idle()

    def run_once() -> None:
        if state["busy"]:
            return
        state["busy"] = True
        state["q"] = int(s_q.val)
        state["p"] = int(s_p.val)
        state["u_vec"][state["p"]] = float(s_u.val)
        set_status(
            f"q={state['q']}  p={state['p']}  u={state['u_vec'][state['p']]:.3f}  |  running…"
        )
        fig.canvas.flush_events()

        t0 = time.perf_counter()
        try:
            img = generate(state["q"], state["u_vec"], cfg=cfg)
            dt = time.perf_counter() - t0
            state["img"] = img
            im.set_data(img)
            im.set_clim(0.0, 1.0)
            set_status(
                f"q={state['q']}  p={state['p']}  u={state['u_vec'][state['p']]:.3f}  |  "
                f"{dt:.2f}s @ {cfg.baud} baud"
            )
            fig.canvas.draw()
            fig.canvas.flush_events()
        except (RuntimeError, ValueError, OSError, TimeoutError) as e:
            set_status(f"Error: {e}")
        finally:
            state["busy"] = False

    def schedule_run() -> None:
        timer = state["timer"]
        if timer is not None:
            timer.stop()
        timer = fig.canvas.new_timer(interval=int(args.debounce_ms))
        timer.single_shot = True
        timer.add_callback(run_once)
        state["timer"] = timer
        timer.start()

    def on_p(val: float) -> None:
        state["u_vec"][state["p"]] = float(s_u.val)
        state["p"] = int(val)
        s_u.set_val(float(state["u_vec"][state["p"]]))

    def on_u(val: float) -> None:
        state["u_vec"][state["p"]] = float(val)
        schedule_run()

    def on_q(val: float) -> None:
        state["q"] = int(val)
        schedule_run()

    s_q.on_changed(on_q)
    s_p.on_changed(on_p)
    s_u.on_changed(on_u)

    run_once()
    plt.show()
    close_session()


if __name__ == "__main__":
    main()

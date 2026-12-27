from __future__ import annotations

import argparse
import atexit
import time
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.widgets import Slider

from fpga.fpga_client import FpgaConfig, P, Q, close_session, generate

RUN_DIR = Path("data/kaem_celeb_a").resolve()


def load_pdf() -> tuple[np.ndarray | None, np.ndarray | None, np.ndarray | None]:
    z_path = RUN_DIR / "pdf_z.npy"
    pdf_path = RUN_DIR / "pdf.npy"
    lut_path = RUN_DIR / "inv_cdf_lut.npy"

    if not (z_path.is_file() and pdf_path.is_file()):
        return None, None, None

    z = np.load(z_path)
    pdf = np.load(pdf_path)
    lut = np.load(lut_path) if lut_path.is_file() else None
    return z, pdf, lut


def z_from_u(lut: np.ndarray, q: int, p: int, u: float) -> float:
    """z = F^{-1}(u) via linear interp on the inverse-CDF LUT."""
    row = lut[q, p].astype(np.float64)
    L = row.shape[0]
    if L == 1:
        return float(row[0])

    uu = np.linspace(0.0, 1.0, L)  # LUT was built on u = linspace(0, 1, L)
    return float(np.interp(float(u), uu, row))


def main() -> None:
    ap = argparse.ArgumentParser(description="KAEM on FPGA")
    ap.add_argument("--port", default="/dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=1_500_000)
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument(
        "--poll-ms",
        type=int,
        default=2000,
        help="Max ms to wait for ap_done (poll every 1 ms until this)",
    )
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument(
        "--debounce-ms",
        type=int,
        default=120,
        help="Wait this long after last slider move before FPGA re-run",
    )
    args = ap.parse_args()

    cfg = FpgaConfig(
        port=args.port,
        baud=args.baud,
        timeout=args.timeout,
        poll_ms=args.poll_ms,
    )
    atexit.register(close_session)

    pdf_z, pdf, lut = load_pdf()
    span = lut.max(axis=-1) - lut.min(axis=-1)
    q0, p0 = map(int, np.argwhere(span > 1.0)[0])
    if pdf_z is None:
        print(f"Missing {RUN_DIR}/pdf_z.npy or pdf.npy for density plot")

    rng = np.random.default_rng(args.seed)
    state = {
        "q": int(np.clip(q0, 0, Q - 1)),
        "p": int(np.clip(p0, 0, P - 1)),
        "u_vec": rng.random(P).astype(np.float64),
        "busy": False,
        "img": np.zeros((64, 64, 3), dtype=np.float32),
        "timer": None,
    }

    fig, (ax_img, ax_pdf) = plt.subplots(1, 2, figsize=(11.0, 5.5))
    plt.subplots_adjust(left=0.06, right=0.98, top=0.88, bottom=0.28, wspace=0.28)

    im = ax_img.imshow(state["img"], vmin=0.0, vmax=1.0, interpolation="nearest")
    ax_img.set_title("FPGA output")
    ax_img.axis("off")

    (pdf_line,) = ax_pdf.plot([], [], color="C0", lw=2.0, label="KAN density")
    z_line = ax_pdf.axvline(0.0, color="C3", lw=2.0, label="z(u)")
    ax_pdf.set_xlabel("z")
    ax_pdf.set_ylabel("PDF")
    ax_pdf.set_ylim(bottom=0.0)
    ax_pdf.grid(True, linestyle=":", alpha=0.6)
    ax_pdf.legend(loc="upper right", fontsize=8)
    ax_pdf.set_title("density")

    fill_poly: dict = {"artist": None}
    status = fig.text(0.5, 0.95, "Opening FPGA", ha="center", fontsize=10)

    ax_q = fig.add_axes([0.12, 0.16, 0.76, 0.03])
    ax_p = fig.add_axes([0.12, 0.11, 0.76, 0.03])
    ax_u = fig.add_axes([0.12, 0.06, 0.76, 0.03])
    s_q = Slider(ax_q, "q", 0, Q - 1, valinit=state["q"], valstep=1)
    s_p = Slider(ax_p, "p (dim)", 0, P - 1, valinit=state["p"], valstep=1)
    s_u = Slider(ax_u, "u[p]", 0.0, 1.0, valinit=float(state["u_vec"][state["p"]]))

    def set_status(msg: str) -> None:
        status.set_text(msg)
        fig.canvas.draw_idle()

    def update_pdf_panel() -> None:
        q, p = state["q"], state["p"]
        u = float(state["u_vec"][p])

        if pdf_z is None or pdf is None:
            ax_pdf.set_title(f"q={q} p={p} (no pdf files)")
            pdf_line.set_data([], [])
            return

        z_qp = pdf_z[:, q, p]
        pdf_qp = pdf[:, q, p]
        pdf_line.set_data(z_qp, pdf_qp)
        if fill_poly["artist"] is not None:
            fill_poly["artist"].remove()

        fill_poly["artist"] = ax_pdf.fill_between(z_qp, pdf_qp, color="C0", alpha=0.30)

        if lut is not None:
            z_star = z_from_u(lut, q, p, u)
            z_line.set_xdata([z_star, z_star])
            ax_pdf.set_title(f"density  q={q}  p={p}  u={u:.3f} -> z={z_star:.3f}")

        else:
            ax_pdf.set_title(f"density  q={q}  p={p}  u={u:.3f}")

        ax_pdf.relim()
        ax_pdf.autoscale_view(scalex=True, scaley=True)
        ymax = float(np.max(pdf_qp)) if pdf_qp.size else 1.0
        ax_pdf.set_ylim(0.0, max(ymax * 1.15, 1e-6))

    def run_once() -> None:
        """Debounced FPGA frame."""
        if state["busy"]:
            return

        state["busy"] = True
        state["q"] = int(s_q.val)
        state["p"] = int(s_p.val)
        state["u_vec"][state["p"]] = float(s_u.val)
        update_pdf_panel()

        set_status(
            f"q={state['q']}  p={state['p']}  u={state['u_vec'][state['p']]:.3f}  |  running…"
        )
        fig.canvas.draw_idle()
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
        update_pdf_panel()
        fig.canvas.draw_idle()

    def on_u(val: float) -> None:
        state["u_vec"][state["p"]] = float(val)
        update_pdf_panel()
        fig.canvas.draw_idle()
        schedule_run()

    def on_q(val: float) -> None:
        state["q"] = int(val)
        update_pdf_panel()
        fig.canvas.draw_idle()
        schedule_run()

    s_q.on_changed(on_q)
    s_p.on_changed(on_p)
    s_u.on_changed(on_u)

    update_pdf_panel()
    run_once()  # opens Vivado + UART once
    plt.show()
    close_session()


if __name__ == "__main__":
    main()

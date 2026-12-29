from __future__ import annotations

import numpy as np
import torch
from brevitas.graph.calibrate import calibration_mode
from utils import (
    IMG_DIR,
    QAT_CKPT,
    SEED,
    WEIGHT_DIR,
    _load_prior,
    config,
    plot_sample,
    sample_batch_float,
    sample_batch_hw,
)

from kaem_hls import (
    GENFloat,
    QuantGEN,
    load_weights,
    make_gen_spec,
    unwrap_quant,
)

STEPS = 10000
BATCH = 64
LR = 1e-6
LOG_EVERY = 100
PLOT_EVERY = 500


def _read_input_scale(quant_gen: QuantGEN) -> float:
    s = quant_gen.inp.act_quant.scale()
    return float(s.detach().cpu().numpy().reshape(-1)[0])


def main() -> None:
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    lut, alpha = _load_prior()
    rng = np.random.default_rng(SEED)

    layers = make_gen_spec(config.model.gen, config.model.z_dim, sum_latent=False)
    teacher = GENFloat(layers)
    student = QuantGEN(layers)
    load_weights(teacher, WEIGHT_DIR)
    load_weights(student, WEIGHT_DIR)
    teacher.eval().to(device)
    student.to(device)

    # Bootstrap scale -> freeze teacher -> train student
    print("calibrate scales")
    student.eval()
    with torch.no_grad(), calibration_mode(student):
        for _ in range(20):
            student(sample_batch_float(lut, alpha, 32, rng).to(device))

    scale = _read_input_scale(student)
    print(f"bootstrap input_scale={scale:.8e}")

    with torch.no_grad(), calibration_mode(student):
        for _ in range(20):
            student(sample_batch_hw(lut, alpha, scale, 32, rng).to(device))

    scale = _read_input_scale(student)
    print(f"hw input_scale={scale:.8e}")

    student.train()
    opt = torch.optim.Adam(student.parameters(), lr=LR)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=STEPS, eta_min=1e-7)

    print()
    print(f"QAT distill: steps={STEPS} batch={BATCH} lr={LR} device={device}")
    for step in range(1, STEPS + 1):
        z = sample_batch_hw(lut, alpha, scale, BATCH, rng).to(device)
        with torch.no_grad():
            y_t = teacher(z)

        y_s = student(z)
        loss = torch.mean((y_s - y_t) ** 2)
        opt.zero_grad(set_to_none=True)
        loss.backward()
        opt.step()
        sched.step()

        if step % LOG_EVERY == 0 or step == 1:
            print(f"  step {step:5d}  mse={float(loss.detach().item()):.6e}")

        if step % PLOT_EVERY == 0 or step == STEPS:
            student.eval()
            with torch.no_grad():
                z1 = sample_batch_hw(lut, alpha, scale, 1, rng).to(device)
                yf = teacher(z1).cpu()
                yq = unwrap_quant(student(z1)).cpu()

            plot_sample(
                yf.numpy(),
                yq.numpy(),
                f"QAT step {step}",
                IMG_DIR / "qat_progress.png",
            )
            student.train()

    student.eval()
    torch.save(
        {
            "state_dict": student.state_dict(),
            "input_scale": np.float32(scale),
            "steps": STEPS,
        },
        QAT_CKPT,
    )
    print(f"wrote {QAT_CKPT}")

    # Final host check
    with torch.no_grad():
        z = sample_batch_hw(lut, alpha, scale, 4, rng).to(device)
        y_t = teacher(z).cpu()
        y_s = unwrap_quant(student(z)).cpu()

    diff = (y_t - y_s).abs()
    print(f"final max abs={float(diff.max()):.6e}  mean abs={float(diff.mean()):.6e}")
    plot_sample(
        y_t[:1].numpy(),
        y_s[:1].numpy(),
        "QAT final (teacher vs student)",
        IMG_DIR / "qat_final.png",
    )


if __name__ == "__main__":
    main()

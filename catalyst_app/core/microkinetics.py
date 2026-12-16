import io
import numpy as np
import matplotlib.pyplot as plt
from scipy.integrate import solve_ivp
from scipy.stats import linregress
from typing import Dict, List, Any, Optional, Tuple

J_TO_EV = 6.2415098e18
H_PLANCK = 6.626068e-34
KB_SI = 1.380650e-23
KB_EV = KB_SI * J_TO_EV

CONTRAST_PALETTE = [
    "#007BFF",  # Royal Blue
    "#DC2626",  # Crimson Red
    "#059669",  # Emerald Green
    "#D97706",  # Amber / Warm Gold
    "#7C3AED",  # Royal Purple
    "#0891B2",  # Cyan / Teal
    "#EA580C",  # Burnt Orange
    "#475569",  # Slate Dark
    "#DB2777",  # Magenta / Pink
    "#2563EB",  # Deep Blue
]


def compute_rate_constants(
    dg0: np.ndarray,
    gf0: np.ndarray,
    step_types: np.ndarray,
    u_pot: float,
    ph: float = 0.0,
    temperature: float = 298.15,
    beta: float = 0.5,
    a_chem: float = 5.76e9,
    a_elec: float = 1.00e9,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Computes potential- and pH-dependent free energies, forward rate constants, and reverse rate constants."""
    n_steps = len(dg0)
    kbt = KB_EV * temperature
    che_shift = u_pot + 0.0592 * ph

    dg_pot = np.empty(n_steps, dtype=float)
    gf_pot = np.empty(n_steps, dtype=float)

    for i in range(n_steps):
        st = step_types[i]
        if st == 1:
            # Anodic oxidation: DG(U) = DG0 - e(U + 0.0592*pH)
            dg_pot[i] = dg0[i] - che_shift
            gf_pot[i] = gf0[i] - beta * (che_shift - dg0[i])
        elif st == -1:
            # Cathodic reduction: DG(U) = DG0 + e(U + 0.0592*pH)
            dg_pot[i] = dg0[i] + che_shift
            gf_pot[i] = gf0[i] + beta * (che_shift + dg0[i])
        else:
            # Pure chemical step (independent of electrode potential)
            dg_pot[i] = dg0[i]
            gf_pot[i] = gf0[i]

    ga = np.maximum(np.maximum(dg_pot, gf_pot), 0.0)
    # Clip exponent arguments to avoid floating-point overflow/underflow
    exp_ga = np.exp(-np.clip(ga / kbt, -500.0, 500.0))
    k_eq = np.exp(-np.clip(dg_pot / kbt, -500.0, 500.0))

    k_for = np.empty(n_steps, dtype=float)
    for i in range(n_steps):
        prefactor = a_elec if step_types[i] != 0 else a_chem
        k_for[i] = prefactor * exp_ga[i]

    k_rev = k_for / np.maximum(k_eq, 1e-300)
    return dg_pot, k_for, k_rev


def solve_steady_state_cycle(
    k_for: np.ndarray,
    k_rev: np.ndarray,
    act_for: np.ndarray,
    act_rev: np.ndarray,
    t_end: float = 1e6,
) -> np.ndarray:
    """Solves the cyclic N-state microkinetic steady state (d(theta)/dt = 0, sum(theta) = 1)
    directly via row-equilibrated linear algebra in microseconds, with BDF ODE fallback.
    State indexing:
      y[0 .. N-2] = adsorbed intermediates
      y[N-1]      = free active site (*)
    Step i connects state (i - 1) mod N -> state i mod N.
    """
    n = len(k_for)
    kf_eff = k_for * act_for
    kr_eff = k_rev * act_rev

    # Exact linear steady-state operator J * theta = 0 (since rates are linear in coverages)
    jac = np.zeros((n, n), dtype=float)
    for k in range(n):
        prev_idx = (k - 1) % n
        next_idx = (k + 1) % n
        jac[k, prev_idx] += kf_eff[k]
        jac[k, k] -= (kr_eff[k] + kf_eff[next_idx])
        jac[k, next_idx] += kr_eff[next_idx]

    # Replace the redundant conservation equation with sum(theta) = 1 and row-equilibrate for conditioning
    a_mat = jac.copy()
    b_vec = np.zeros(n, dtype=float)
    a_mat[-1, :] = 1.0
    b_vec[-1] = 1.0

    for i in range(n - 1):
        row_scale = float(np.max(np.abs(a_mat[i, :])))
        if row_scale > 0.0:
            a_mat[i, :] /= row_scale

    try:
        theta = np.linalg.solve(a_mat, b_vec)
        theta = np.clip(theta, 0.0, 1.0)
        s = float(np.sum(theta))
        if s > 0.0 and np.all(np.isfinite(theta)):
            theta /= s
            return theta
    except np.linalg.LinAlgError:
        pass

    # Fallback: BDF integration over short physical relaxation window
    def rhs(_t, y):
        y_prev = np.roll(y, 1)
        rates = kf_eff * y_prev - kr_eff * y
        return rates - np.roll(rates, -1)

    y0 = np.zeros(n, dtype=float)
    y0[-1] = 1.0
    sol = solve_ivp(rhs, t_span=(0.0, 10.0), y0=y0, method="BDF", jac=jac, atol=1e-10, rtol=1e-8)
    if sol.success and sol.y.shape[1] > 0:
        theta = np.clip(sol.y[:, -1], 0.0, 1.0)
        s = float(np.sum(theta))
        if s > 0.0:
            theta /= s
            return theta
    return y0


def run_microkinetic_simulation(
    surface_name: str,
    model: Dict[str, Any],
    dg0: List[float],
    gf0: Optional[List[float]] = None,
    u_min: float = 1.10,
    u_max: float = 2.30,
    n_points: int = 301,
    ph: float = 0.0,
    temperature: float = 298.15,
    beta: float = 0.5,
    a_chem: float = 5.76e9,
    a_elec: float = 1.00e9,
    x_h2o: float = 1.0,
    x_h2: float = 1.0,
    x_o2: float = 2.34e-5,
    reference_u: Optional[float] = None,
    descriptor_value: Optional[float] = None,
) -> Dict[str, Any]:
    """Runs a full potential-sweep microkinetic simulation for one catalyst."""
    dg0_arr = np.asarray(dg0, dtype=float)
    n_steps = len(dg0_arr)
    gf0_arr = np.asarray(gf0 if gf0 is not None else [0.0] * n_steps, dtype=float)
    step_types = np.asarray(model["step_types"], dtype=int)

    act_for_list, act_rev_list = model["get_activities"](x_h2o, x_h2, x_o2)
    act_for = np.asarray(act_for_list, dtype=float)
    act_rev = np.asarray(act_rev_list, dtype=float)

    u_grid = np.linspace(u_min, u_max, n_points)
    coverages = np.zeros((n_points, n_steps), dtype=float)
    rates_for = np.zeros((n_points, n_steps), dtype=float)
    rates_rev = np.zeros((n_points, n_steps), dtype=float)
    rates_net = np.zeros((n_points, n_steps), dtype=float)

    for idx, u_val in enumerate(u_grid):
        _, k_for, k_rev = compute_rate_constants(
            dg0_arr, gf0_arr, step_types, u_val,
            ph=ph, temperature=temperature, beta=beta,
            a_chem=a_chem, a_elec=a_elec
        )
        theta = solve_steady_state_cycle(k_for, k_rev, act_for, act_rev)
        theta_prev = np.roll(theta, 1)

        rf = k_for * act_for * theta_prev
        rr = k_rev * act_rev * theta
        rn = rf - rr

        coverages[idx, :] = theta
        rates_for[idx, :] = rf
        rates_rev[idx, :] = rr
        rates_net[idx, :] = rn

    # Reference potential for RDS identification and descriptor correlation
    ref_u = reference_u if reference_u is not None else float(model.get("reference_u", 0.5 * (u_min + u_max)))
    ref_idx = int(np.argmin(np.abs(u_grid - ref_u)))
    actual_ref_u = float(u_grid[ref_idx])

    # For OER (5-step cycle), use Step 4 (index 3: O* + H2O -> OOH* + H+ + e-) as the overall TOF step
    if str(model.get("reaction", "")).upper() == "OER" and n_steps >= 4:
        rds_idx = 3
    else:
        rds_idx = int(np.argmin(rates_for[ref_idx, :]))
    tof_forward_curve = np.maximum(rates_for[:, rds_idx], 1e-30)
    tof_net_curve = np.maximum(np.mean(rates_net, axis=1), 1e-30)

    log10_tof_for = np.log10(tof_forward_curve)
    log10_tof_net = np.log10(tof_net_curve)

    desc_val = descriptor_value if descriptor_value is not None else float(model.get("descriptor_value", dg0_arr[0]))

    return {
        "surface": surface_name,
        "reaction": model["reaction"],
        "u_grid": u_grid,
        "coverages": coverages,
        "rates_for": rates_for,
        "rates_rev": rates_rev,
        "rates_net": rates_net,
        "tof_forward": tof_forward_curve,
        "tof_net": tof_net_curve,
        "log10_tof_for": log10_tof_for,
        "log10_tof_net": log10_tof_net,
        "rds_idx": rds_idx,
        "rds_label": model["step_short_labels"][rds_idx],
        "ref_idx": ref_idx,
        "ref_u": actual_ref_u,
        "tof_at_ref": float(tof_forward_curve[ref_idx]),
        "net_tof_at_ref": float(tof_net_curve[ref_idx]),
        "log10_tof_at_ref": float(log10_tof_for[ref_idx]),
        "log10_net_tof_at_ref": float(log10_tof_net[ref_idx]),
        "dominant_species_at_ref": model["species_labels"][int(np.argmax(coverages[ref_idx, :]))],
        "dominant_theta_at_ref": float(np.max(coverages[ref_idx, :])),
        "descriptor_value": desc_val,
        "dg0": dg0_arr.tolist(),
    }


def render_mk_coverages(
    model: Dict[str, Any],
    mk_res: Dict[str, Any],
    u_xlim: Optional[Tuple[float, float]] = None,
) -> bytes:
    """Renders steady-state surface coverage (theta_i vs. U) plot."""
    fig, ax = plt.subplots(figsize=(8.0, 5.2), dpi=300)
    u_grid = mk_res["u_grid"]
    coverages = mk_res["coverages"]
    species = model["species_labels"]

    for i, sp_lbl in enumerate(species):
        c = CONTRAST_PALETTE[i % len(CONTRAST_PALETTE)]
        is_free = "*" == sp_lbl.strip() or "Free site" in sp_lbl
        ls = "--" if is_free else "-"
        ax.plot(u_grid, coverages[:, i], linestyle=ls, color=c, linewidth=2.2, label=sp_lbl)

    ax.set_xlabel("Electrode Potential $U$ (V vs. RHE)", fontsize=11, fontweight="bold")
    ax.set_ylabel("Surface Coverage $\\theta_i$ (a.u.)", fontsize=11, fontweight="bold")
    ax.set_title(
        f"{model['reaction']} Steady-State Surface Coverage — {mk_res['surface']}",
        fontsize=12, fontweight="bold", pad=12
    )
    if u_xlim is not None:
        ax.set_xlim(u_xlim)
    ax.set_ylim(-0.06, 1.08)
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend(loc="best", frameon=True, framealpha=0.92, fontsize=9)
    plt.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=300)
    plt.close(fig)
    return buf.getvalue()


def render_mk_rates(
    model: Dict[str, Any],
    mk_res: Dict[str, Any],
    u_xlim: Optional[Tuple[float, float]] = None,
    use_net_rate: bool = False,
) -> bytes:
    """Renders elementary step rates and overall Turnover Frequency (log10(Rate) vs. U)."""
    fig, ax = plt.subplots(figsize=(8.0, 5.2), dpi=300)
    u_grid = mk_res["u_grid"]
    tof_curve = mk_res["log10_tof_net"] if use_net_rate else mk_res["log10_tof_for"]
    ax.plot(u_grid, tof_curve, "k--", linewidth=2.4, zorder=6, label=f"Overall TOF (RDS: Step {mk_res['rds_idx'] + 1})")

    ax.set_xlabel("Electrode Potential $U$ (V vs. RHE)", fontsize=11, fontweight="bold")
    ylabel = r"$\log_{10}(\mathrm{Net\ Rate})\ [\mathrm{site}^{-1}\ \mathrm{s}^{-1}]$" if use_net_rate else r"$\log_{10}(\mathrm{Rate})\ [\mathrm{site}^{-1}\ \mathrm{s}^{-1}]$"
    ax.set_ylabel(ylabel, fontsize=11, fontweight="bold")
    ax.set_title(
        f"{model['reaction']} Elementary Rates & TOF — {mk_res['surface']}",
        fontsize=12, fontweight="bold", pad=12
    )
    if u_xlim is not None:
        ax.set_xlim(u_xlim)
    ax.set_ylim(-15, 11)
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend(loc="lower right", frameon=True, framealpha=0.92, fontsize=8)
    plt.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=300)
    plt.close(fig)
    return buf.getvalue()


def render_mk_multi_tof(
    model: Dict[str, Any],
    results_list: List[Dict[str, Any]],
    u_xlim: Optional[Tuple[float, float]] = None,
    use_net_rate: bool = False,
) -> bytes:
    """Overlays log10(TOF) vs. U across multiple catalysts."""
    fig, ax = plt.subplots(figsize=(8.5, 5.4), dpi=300)
    linestyles = ["-", "--", "-."]

    for idx, res in enumerate(results_list):
        c = CONTRAST_PALETTE[idx % len(CONTRAST_PALETTE)]
        ls = linestyles[(idx // len(CONTRAST_PALETTE)) % len(linestyles)]
        tof_vals = res["log10_tof_net"] if use_net_rate else res["log10_tof_for"]
        ref_tof = res["log10_net_tof_at_ref"] if use_net_rate else res["log10_tof_at_ref"]
        ax.plot(
            res["u_grid"],
            tof_vals,
            linestyle=ls,
            color=c,
            linewidth=2.2,
            label=f"{res['surface']} (log TOF={ref_tof:+.2f})"
        )

    ax.axvline(results_list[0]["ref_u"], color="#64748b", linestyle=":", linewidth=1.3,
               label=f"Reference U = {results_list[0]['ref_u']:.2f} V")
    ax.set_xlabel("Electrode Potential $U$ (V vs. RHE)", fontsize=11, fontweight="bold")
    ax.set_ylabel(r"$\log_{10}(\mathrm{TOF})\ [\mathrm{site}^{-1}\ \mathrm{s}^{-1}]$", fontsize=11, fontweight="bold")
    ax.set_title(
        f"Multi-Catalyst {model['reaction']} Turnover Frequency (TOF) Comparison",
        fontsize=12, fontweight="bold", pad=12
    )
    if u_xlim is not None:
        ax.set_xlim(u_xlim)
    ax.set_ylim(-10, 10)
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend(loc="best", frameon=True, framealpha=0.92, fontsize=8.5)
    plt.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=300)
    plt.close(fig)
    return buf.getvalue()


def render_mk_kinetic_volcano(
    model: Dict[str, Any],
    results_list: List[Dict[str, Any]],
    use_net_rate: bool = False,
    normalize_to_best: bool = False,
    custom_x_label: Optional[str] = None,
) -> bytes:
    """Renders Kinetic Volcano plot (log10(TOF) at reference U vs. electronic/thermodynamic descriptor)
    with automatic piecewise linear regression on left and right volcano branches.
    """
    fig, ax = plt.subplots(figsize=(8.2, 5.4), dpi=300)

    x_vals = np.array([float(r["descriptor_value"]) for r in results_list], dtype=float)
    raw_y = np.array(
        [float(r["log10_net_tof_at_ref"] if use_net_rate else r["log10_tof_at_ref"]) for r in results_list],
        dtype=float
    )

    if normalize_to_best and len(raw_y) > 0:
        denom = np.max(np.abs(raw_y)) if np.max(np.abs(raw_y)) > 1e-9 else 1.0
        # Match notebook normalization convention when reference TOF is non-zero
        ref_peak = raw_y[int(np.argmax(raw_y))]
        if abs(ref_peak) > 1e-6:
            y_vals = raw_y / abs(ref_peak)
        else:
            y_vals = raw_y / denom
        y_label = r"Normalized $\log_{10}(\mathrm{TOF})$"
    else:
        y_vals = raw_y
        y_label = rf"$\log_{{10}}(\mathrm{{TOF}})$ at $U = {results_list[0]['ref_u']:.2f}$ V $[\mathrm{{site}}^{{-1}}\ \mathrm{{s}}^{{-1}}]$"

    for idx, (res, x, y) in enumerate(zip(results_list, x_vals, y_vals)):
        c = CONTRAST_PALETTE[idx % len(CONTRAST_PALETTE)]
        ax.scatter([x], [y], color=c, s=115, zorder=6, edgecolors="#0f172a", linewidths=1.1, label=res["surface"])
        ax.annotate(
            res["surface"],
            xy=(x, y),
            xytext=(0, 8),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=8.5,
            fontweight="bold",
            color=c,
        )

    # Automatic piecewise linear regression around peak catalyst when >= 4 points span both sides
    if len(x_vals) >= 4:
        peak_idx = int(np.argmax(y_vals))
        x_peak = x_vals[peak_idx]
        left_mask = x_vals <= x_peak
        right_mask = x_vals >= x_peak

        if np.sum(left_mask) >= 2 and np.sum(right_mask) >= 2 and len(np.unique(x_vals[left_mask])) >= 2 and len(np.unique(x_vals[right_mask])) >= 2:
            m1, c1, _, _, _ = linregress(x_vals[left_mask], y_vals[left_mask])
            m2, c2, _, _, _ = linregress(x_vals[right_mask], y_vals[right_mask])

            if abs(m1 - m2) > 1e-6:
                x_inter = (c2 - c1) / (m1 - m2)
            else:
                x_inter = x_peak

            x_min_plot = float(np.min(x_vals)) - 0.15
            x_max_plot = float(np.max(x_vals)) + 0.15
            x_inter_clamped = float(np.clip(x_inter, x_min_plot, x_max_plot))

            xl = np.linspace(x_min_plot, x_inter_clamped, 100)
            xr = np.linspace(x_inter_clamped, x_max_plot, 100)
            ax.plot(xl, m1 * xl + c1, "-", color="#1e293b", linewidth=1.6, alpha=0.8, label="Volcano Trend Fit")
            ax.plot(xr, m2 * xr + c2, "-", color="#1e293b", linewidth=1.6, alpha=0.8)

    x_pad = max(0.15, 0.15 * (float(np.max(x_vals)) - float(np.min(x_vals))))
    y_pad = max(0.25, 0.18 * (float(np.max(y_vals)) - float(np.min(y_vals))))
    ax.set_xlim(float(np.min(x_vals)) - x_pad, float(np.max(x_vals)) + x_pad)
    ax.set_ylim(float(np.min(y_vals)) - y_pad, float(np.max(y_vals)) + y_pad)

    ax.set_xlabel(custom_x_label if custom_x_label else model["descriptor_label"], fontsize=11, fontweight="bold")
    ax.set_ylabel(y_label, fontsize=11, fontweight="bold")
    ax.set_title(
        f"{model['reaction']} Microkinetic Volcano ($U = {results_list[0]['ref_u']:.2f}$ V vs. RHE)",
        fontsize=12, fontweight="bold", pad=12
    )
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend(loc="best", frameon=True, framealpha=0.92, fontsize=8.5)
    plt.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=300)
    plt.close(fig)
    return buf.getvalue()

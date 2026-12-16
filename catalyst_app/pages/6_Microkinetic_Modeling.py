import os
import sys
import io
import re
import streamlit as st
import pandas as pd
import numpy as np
import openpyxl

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from components.ui_components import (
    module_header,
    sub_section_header,
    highlight_box,
    inject_global_css,
    style_sidebar,
    render_sidebar_progress,
)
from config import get_reaction
from core.excel_manager import (
    extract_zip_to_dict,
    build_zip_from_dict,
    find_excel_file,
    detect_reaction_type,
    extract_thermochem_robust,
)
from core.microkinetics import (
    run_microkinetic_simulation,
    render_mk_coverages,
    render_mk_rates,
    render_mk_multi_tof,
    render_mk_kinetic_volcano,
)

inject_global_css()
style_sidebar()
render_sidebar_progress(100)

module_header(
    "06",
    "Microkinetic Modeling (MKM)",
    "Steady-state surface coverage ODE solver, Turnover Frequency (TOF) curves, and kinetic volcano plots directly from Excel data",
)

highlight_box(
    "<b>Objective:</b> Automatically extracts elementary reaction Gibbs free energies (&Delta;G<sub>i</sub><sup>0</sup>) "
    "from your populated project Excel tracking workbook(s) and couples them with Transition State Theory (TST) "
    "and stiff steady-state ODE integration (<code>BDF</code> with analytical Jacobian) to compute "
    "<b>surface coverages (&theta;<sub>i</sub> vs. U)</b>, <b>Turnover Frequency (log<sub>10</sub> TOF vs. U)</b>, "
    "and <b>Kinetic Volcanoes</b>.",
    box_type="info",
)

sim_mode = st.selectbox(
    "Simulation Input Mode:",
    [
        "Single Catalyst (Upload Project ZIP with Excel Workbook)",
        "Multi-Catalyst Screening & Kinetic Volcano (Upload Multi-Surface ZIP with Excel Workbooks)",
    ],
    index=0,
    key="mk_sim_mode",
)

# --- Kinetic & Operating Conditions ---
with st.expander("⚙️ Kinetic Parameters & Potential Sweep Settings", expanded=True):
    k_col1, k_col2, k_col3, k_col4 = st.columns(4)
    with k_col1:
        u_min = st.number_input("Min Potential U_min (V vs RHE)", value=1.10, step=0.05, key="mk_umin")
    with k_col2:
        u_max = st.number_input("Max Potential U_max (V vs RHE)", value=2.30, step=0.05, key="mk_umax")
    with k_col3:
        ref_u = st.number_input(
            "Reference Potential U_ref (V vs RHE)",
            value=1.50,
            step=0.05,
            help="Potential at which RDS and kinetic volcano TOF are evaluated.",
            key="mk_uref",
        )
    with k_col4:
        ph_val = st.number_input("Solution pH", value=0.0, min_value=0.0, max_value=14.0, step=0.5, key="mk_ph")

    p_col1, p_col2, p_col3, p_col4 = st.columns(4)
    with p_col1:
        temp_k = st.number_input("Temperature T (K)", value=298.15, min_value=200.0, max_value=600.0, step=5.0, key="mk_temp")
    with p_col2:
        beta_val = st.number_input("Transfer Coefficient β", value=0.50, min_value=0.10, max_value=0.90, step=0.05, key="mk_beta")
    with p_col3:
        a_elec = st.number_input(
            "Electrochemical Prefactor A_elec (s⁻¹)",
            value=1.0e9,
            format="%.2e",
            key="mk_aelec",
        )
    with p_col4:
        a_chem = st.number_input(
            "Chemical Prefactor A_chem (s⁻¹)",
            value=5.76e9,
            format="%.2e",
            key="mk_achem",
        )

    r_col1, r_col2, r_col3, r_col4 = st.columns(4)
    with r_col1:
        n_pts = st.slider("Potential Grid Points", min_value=101, max_value=501, value=251, step=50, key="mk_npts")
    with r_col2:
        x_h2o = st.number_input("H₂O Activity (x_H2O)", value=1.0, min_value=1e-6, max_value=10.0, step=0.1, key="mk_xh2o")
    with r_col3:
        x_o2 = st.number_input("O₂ Mole Fraction (x_O2)", value=2.34e-5, format="%.2e", key="mk_xo2")
    with r_col4:
        rate_basis = st.selectbox(
            "Rate / TOF Definition:",
            ["Forward Rate at RDS (Notebook Standard)", "Net Cycle Rate (r_f - r_r)"],
            index=0,
            key="mk_rate_basis",
        )
    use_net_rate = rate_basis.startswith("Net")

st.markdown("---")


def _load_catalyst_mk_from_workbook(wb: openpyxl.Workbook, reaction, fallback_surface: str) -> dict:
    """Extracts ΔG⁰ steps from Excel sheets (5-gibbs / 5-gibbs-steps if populated, otherwise evaluated from 1-4)."""
    raw_data = extract_thermochem_robust(wb, reaction.name)
    if not raw_data.get("surface") or raw_data["surface"] in ["Surface", "<surface>", ""]:
        raw_data["surface"] = fallback_surface

    thermo = reaction.calculate_thermodynamics(raw_data, 0.0, 0.0)

    # Override with explicit numeric values in sheet 5 if already calculated/saved in Excel
    if reaction.name == "HER" and "5-gibbs" in wb.sheetnames:
        ws5 = wb["5-gibbs"]
        g1 = ws5.cell(row=2, column=3).value
        g2 = ws5.cell(row=2, column=4).value
        if isinstance(g1, (int, float)):
            thermo["dg_volmer"] = float(g1)
            thermo["dg_heyrovsky"] = float(g2) if isinstance(g2, (int, float)) else -float(g1)
    elif reaction.name == "OER" and "5-gibbs-steps" in wb.sheetnames:
        ws5 = wb["5-gibbs-steps"]
        vals = [ws5.cell(row=2, column=c).value for c in range(2, 8)]
        if all(isinstance(v, (int, float)) for v in vals):
            thermo["dg1"] = float(vals[0])
            thermo["dg2"] = float(vals[1])
            thermo["dg3"] = float(vals[2])
            thermo["dg4"] = float(vals[3])
            thermo["dg5"] = float(vals[4])
            thermo["dg6"] = float(vals[5])
            thermo["descriptor"] = float(vals[2])

    mk_model = reaction.get_microkinetic_model(thermo)
    return {
        "surface": thermo["surface"],
        "reaction": reaction,
        "thermo": thermo,
        "model": mk_model,
        "dg0": mk_model["default_dg"],
        "gf0": mk_model["default_gf"],
        "descriptor": mk_model["descriptor_value"],
    }


# =====================================================================
# MODE 1: SINGLE CATALYST MICROKINETIC SIMULATION (FROM EXCEL ZIP)
# =====================================================================
if sim_mode.startswith("Single"):
    sub_section_header("1. Upload Completed Project ZIP (Excel Data Source)", "fa-solid fa-file-excel")

    zip_single = st.file_uploader(
        "Upload Project ZIP (containing populated *_her_data_sheet.xlsx or *_oer_data_sheet.xlsx)",
        type=["zip"],
        key="mk_zip_single",
    )

    if zip_single is not None:
        uploaded_files_dict = extract_zip_to_dict(zip_single.getvalue())
        excel_info = find_excel_file(dict(uploaded_files_dict))
        if not excel_info:
            st.error("No Excel tracking workbook found in the uploaded ZIP archive.")
        else:
            excel_path, excel_bytes = excel_info
            root_match = re.match(r"^([^/]+)/", excel_path)
            excel_root = f"{root_match.group(1)}/" if root_match else ""
            fallback_name = (
                os.path.splitext(os.path.basename(excel_path))[0]
                .replace("_her_data_sheet", "")
                .replace("_oer_data_sheet", "")
                .replace("_orr_data_sheet", "")
            )

            wb = openpyxl.load_workbook(io.BytesIO(excel_bytes), data_only=False)
            detected_rxn = detect_reaction_type(uploaded_files_dict, wb)
            reaction = get_reaction(detected_rxn)
            st.session_state["active_reaction"] = detected_rxn

            try:
                loaded_entry = _load_catalyst_mk_from_workbook(wb, reaction, fallback_name)
            except ValueError as err:
                st.error(f"❌ Incomplete Excel Data: {err}")
                st.stop()

            loaded_model = loaded_entry["model"]
            surface_name = loaded_entry["surface"]
            dg_from_excel = loaded_entry["dg0"]
            gf_from_excel = loaded_entry["gf0"]

            st.success(
                f"Detected Mechanism: **{reaction.name}** ({reaction.full_name}) | "
                f"Catalyst: **{surface_name}** (loaded directly from `{os.path.basename(excel_path)}`)"
            )

            # Display read-only summary table of extracted Excel ΔG⁰ steps
            df_steps_excel = pd.DataFrame([
                {
                    "Step #": f"Step {i + 1}",
                    "Elementary Reaction": loaded_model["step_short_labels"][i],
                    "Step Type": (
                        "Chemical"
                        if loaded_model["step_types"][i] == 0
                        else ("Electrochemical (Oxidation)" if loaded_model["step_types"][i] == 1 else "Electrochemical (Reduction)")
                    ),
                    "Excel ΔG⁰ (eV)": f"{dg_from_excel[i]:+.4f}",
                    "Activation Barrier G_F⁰ (eV)": f"{gf_from_excel[i]:.2f}",
                }
                for i in range(len(dg_from_excel))
            ])
            st.dataframe(df_steps_excel, use_container_width=True)

            if st.button(f"Run {reaction.name} Microkinetic Simulation from Excel →", type="primary", use_container_width=True):
                if u_max <= u_min:
                    st.error("U_max must be strictly greater than U_min.")
                else:
                    with st.spinner("Solving steady-state microkinetic network across potential sweep..."):
                        mk_res = run_microkinetic_simulation(
                            surface_name=surface_name,
                            model=loaded_model,
                            dg0=dg_from_excel,
                            gf0=gf_from_excel,
                            u_min=u_min,
                            u_max=u_max,
                            n_points=n_pts,
                            ph=ph_val,
                            temperature=temp_k,
                            beta=beta_val,
                            a_chem=a_chem,
                            a_elec=a_elec,
                            x_h2o=x_h2o,
                            x_h2=1.0,
                            x_o2=x_o2,
                            reference_u=ref_u,
                        )

                        cov_png = render_mk_coverages(loaded_model, mk_res, u_xlim=(u_min, u_max))
                        rate_png = render_mk_rates(loaded_model, mk_res, u_xlim=(u_min, u_max), use_net_rate=use_net_rate)

                        st.success(f"Microkinetic simulation completed for **{mk_res['surface']}** ({reaction.name})!")

                        m1, m2, m3 = st.columns(3)
                        disp_log_tof = mk_res["log10_net_tof_at_ref"] if use_net_rate else mk_res["log10_tof_at_ref"]
                        with m1:
                            st.metric(
                                f"log₁₀(TOF) at U = {mk_res['ref_u']:.2f} V",
                                f"{disp_log_tof:+.2f} log₁₀(s⁻¹)",
                            )
                        with m2:
                            st.metric(
                                "Kinetic Rate-Determining Step (RDS)",
                                mk_res["rds_label"],
                            )
                        with m3:
                            st.metric(
                                f"Dominant Surface Species at U = {mk_res['ref_u']:.2f} V",
                                f"{mk_res['dominant_species_at_ref']} (θ = {mk_res['dominant_theta_at_ref']:.3f})",
                            )

                        g1, g2 = st.columns(2)
                        with g1:
                            sub_section_header("1. Steady-State Surface Coverages (θᵢ vs. U)", "fa-solid fa-layer-group")
                            st.image(cov_png, caption=f"{reaction.name} Surface Coverage — {mk_res['surface']}", use_container_width=True)
                        with g2:
                            sub_section_header("2. Elementary Rates & Turnover Frequency", "fa-solid fa-chart-line")
                            st.image(rate_png, caption=f"{reaction.name} Elementary Rates & TOF — {mk_res['surface']}", use_container_width=True)

                        sub_section_header("3. Potential-Sweep Microkinetic Data Table", "fa-solid fa-table")
                        df_export = pd.DataFrame({"U (V vs RHE)": np.round(mk_res["u_grid"], 4)})
                        for idx_sp, sp_name in enumerate(loaded_model["species_labels"]):
                            df_export[f"theta_{sp_name}"] = np.round(mk_res["coverages"][:, idx_sp], 6)
                        for idx_st in range(len(dg_from_excel)):
                            df_export[f"log10_r{idx_st + 1}_for"] = np.round(
                                np.log10(np.maximum(mk_res["rates_for"][:, idx_st], 1e-30)), 4
                            )
                        df_export["log10_TOF_for"] = np.round(mk_res["log10_tof_for"], 4)
                        df_export["log10_TOF_net"] = np.round(mk_res["log10_tof_net"], 4)

                        st.dataframe(df_export, use_container_width=True)

                        out_files = dict(uploaded_files_dict)
                        safe_surf = re.sub(r"[^A-Za-z0-9_.-]+", "_", mk_res["surface"])
                        out_files[f"{excel_root}5-data-visual/{reaction.name.lower()}_mk_coverages_{safe_surf}.png"] = cov_png
                        out_files[f"{excel_root}5-data-visual/{reaction.name.lower()}_mk_rates_tof_{safe_surf}.png"] = rate_png
                        out_files[f"{excel_root}5-data-visual/{reaction.name.lower()}_microkinetics_{safe_surf}.csv"] = df_export.to_csv(index=False)
                        out_zip = build_zip_from_dict(out_files)

                        st.download_button(
                            label=f"⬇️ Download {mk_res['surface']} Microkinetic Figures & CSV Archive",
                            data=out_zip,
                            file_name=f"{safe_surf}_Module6_{reaction.name}_Microkinetics.zip",
                            mime="application/zip",
                            use_container_width=True,
                        )

# =====================================================================
# MODE 2: MULTI-CATALYST SCREENING & KINETIC VOLCANO (FROM EXCEL ZIP)
# =====================================================================
else:
    sub_section_header("1. Upload Multi-Surface Project ZIP (Excel Workbooks)", "fa-solid fa-file-excel")

    zip_multi = st.file_uploader(
        "Upload Multi-Surface Project ZIP (containing 2 or more completed Excel tracking workbooks)",
        type=["zip"],
        key="mk_zip_multi",
    )

    if zip_multi is not None:
        m_files = extract_zip_to_dict(zip_multi.getvalue())
        detected_rxn = detect_reaction_type(m_files)
        reaction = get_reaction(detected_rxn)
        st.session_state["active_reaction"] = detected_rxn
        base_model = reaction.get_microkinetic_model()

        loaded_catalysts = []
        excel_errors = []
        for path, data in sorted(m_files.items()):
            if path.endswith((".xlsx", ".xlsm")) and not os.path.basename(path).startswith("~$"):
                fallback_name = (
                    os.path.splitext(os.path.basename(path))[0]
                    .replace("_her_data_sheet", "")
                    .replace("_oer_data_sheet", "")
                    .replace("_orr_data_sheet", "")
                )
                try:
                    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=False)
                    entry = _load_catalyst_mk_from_workbook(wb, reaction, fallback_name)
                    entry["path"] = path
                    loaded_catalysts.append(entry)
                except ValueError as err:
                    excel_errors.append(f"**{os.path.basename(path)}**: {err}")
                except Exception as exc:
                    excel_errors.append(f"**{os.path.basename(path)}**: {exc}")

        for err_msg in excel_errors:
            st.error(f"❌ Incomplete Data in {err_msg}")

        if len(loaded_catalysts) < 2:
            st.error("Please upload a ZIP archive containing at least two completed catalyst Excel workbooks.")
        else:
            st.success(
                f"Detected Mechanism: **{reaction.name}** | Loaded **{len(loaded_catalysts)}** catalyst Excel workbooks!"
            )

            # Display extracted Excel ΔG⁰ table across all uploaded catalysts
            n_steps = len(base_model["default_dg"])
            extracted_table = []
            for ent in loaded_catalysts:
                row_d = {
                    "Catalyst": ent["surface"],
                    "Source Workbook": os.path.basename(ent["path"]),
                    "Descriptor (eV)": f"{ent['descriptor']:+.4f}",
                }
                for i_s in range(n_steps):
                    row_d[f"ΔG{i_s + 1}⁰ (eV)"] = f"{ent['dg0'][i_s]:+.4f}"
                extracted_table.append(row_d)
            st.dataframe(pd.DataFrame(extracted_table), use_container_width=True)

            v_col1, v_col2 = st.columns(2)
            with v_col1:
                normalize_volcano = st.checkbox(
                    "Normalize log₁₀(TOF) to Peak Catalyst (Notebook Style)",
                    value=False,
                    key="mk_norm_volcano",
                )
            with v_col2:
                custom_x_lbl = st.text_input(
                    "Kinetic Volcano X-Axis Label:",
                    value=base_model["descriptor_label"],
                    key=f"mk_xlabel_{reaction.name}",
                )

            if st.button(f"Run Multi-Catalyst {reaction.name} Microkinetics & Generate Volcano →", type="primary", use_container_width=True):
                if u_max <= u_min:
                    st.error("U_max must be strictly greater than U_min.")
                else:
                    with st.spinner(f"Solving coupled microkinetic ODEs for {len(loaded_catalysts)} catalysts..."):
                        results_list = []
                        for ent in loaded_catalysts:
                            res_c = run_microkinetic_simulation(
                                surface_name=ent["surface"],
                                model=ent["model"],
                                dg0=ent["dg0"],
                                gf0=ent["gf0"],
                                u_min=u_min,
                                u_max=u_max,
                                n_points=n_pts,
                                ph=ph_val,
                                temperature=temp_k,
                                beta=beta_val,
                                a_chem=a_chem,
                                a_elec=a_elec,
                                x_h2o=x_h2o,
                                x_h2=1.0,
                                x_o2=x_o2,
                                reference_u=ref_u,
                                descriptor_value=ent["descriptor"],
                            )
                            results_list.append(res_c)

                        multi_tof_png = render_mk_multi_tof(base_model, results_list, u_xlim=(u_min, u_max), use_net_rate=use_net_rate)
                        volcano_png = render_mk_kinetic_volcano(
                            base_model,
                            results_list,
                            use_net_rate=use_net_rate,
                            normalize_to_best=normalize_volcano,
                            custom_x_label=custom_x_lbl,
                        )

                        st.success(f"Successfully simulated {len(results_list)} catalysts for **{reaction.name}**!")

                        c_g1, c_g2 = st.columns(2)
                        with c_g1:
                            sub_section_header("1. Multi-Catalyst TOF vs. Potential", "fa-solid fa-chart-line")
                            st.image(multi_tof_png, caption=f"Comparative {reaction.name} log₁₀(TOF) Curves", use_container_width=True)
                        with c_g2:
                            sub_section_header("2. Microkinetic Volcano Plot", "fa-solid fa-mountain")
                            st.image(volcano_png, caption=f"{reaction.name} Kinetic Volcano at U = {results_list[0]['ref_u']:.2f} V", use_container_width=True)

                        sub_section_header("3. Microkinetic Screening Summary Table", "fa-solid fa-table-list")
                        summary_rows = []
                        for r_c in results_list:
                            summary_rows.append({
                                "Catalyst": r_c["surface"],
                                "Descriptor (eV)": f"{r_c['descriptor_value']:+.3f}",
                                f"log₁₀(TOF_for) at {r_c['ref_u']:.2f} V": f"{r_c['log10_tof_at_ref']:+.3f}",
                                f"log₁₀(TOF_net) at {r_c['ref_u']:.2f} V": f"{r_c['log10_net_tof_at_ref']:+.3f}",
                                "Kinetic RDS": r_c["rds_label"],
                                "Dominant Coverage": f"{r_c['dominant_species_at_ref']} ({r_c['dominant_theta_at_ref']:.2f})",
                            })
                        df_sum = pd.DataFrame(summary_rows)
                        st.dataframe(df_sum, use_container_width=True)

                        with st.expander("🔍 Inspect Individual Catalyst Surface Coverage Plot"):
                            chosen_detail = st.selectbox(
                                "Select Catalyst:",
                                [r_c["surface"] for r_c in results_list],
                                key="mk_detail_select",
                            )
                            chosen_res = next(r_c for r_c in results_list if r_c["surface"] == chosen_detail)
                            det_cov_png = render_mk_coverages(base_model, chosen_res, u_xlim=(u_min, u_max))
                            st.image(det_cov_png, caption=f"Surface Coverages — {chosen_detail}", use_container_width=True)

                        out_dict = dict(m_files)
                        for ent in loaded_catalysts:
                            r_match = re.match(r"^([^/]+)/", ent["path"])
                            r_dir = f"{r_match.group(1)}/" if r_match else ""
                            out_dict[f"{r_dir}5-data-visual/{reaction.name.lower()}_multi_tof_comparison.png"] = multi_tof_png
                            out_dict[f"{r_dir}5-data-visual/{reaction.name.lower()}_kinetic_volcano.png"] = volcano_png
                            out_dict[f"{r_dir}5-data-visual/{reaction.name.lower()}_microkinetic_summary.csv"] = df_sum.to_csv(index=False)

                        for r_c in results_list:
                            s_clean = re.sub(r"[^A-Za-z0-9_.-]+", "_", r_c["surface"])
                            out_dict[f"microkinetics_coverages/{s_clean}_coverage.png"] = render_mk_coverages(
                                base_model, r_c, u_xlim=(u_min, u_max)
                            )

                        multi_zip = build_zip_from_dict(out_dict)
                        st.download_button(
                            label=f"⬇️ Download Multi-Catalyst {reaction.name} Microkinetic Archive (Figures & CSV)",
                            data=multi_zip,
                            file_name=f"MultiCatalyst_{reaction.name}_Microkinetics.zip",
                            mime="application/zip",
                            use_container_width=True,
                        )

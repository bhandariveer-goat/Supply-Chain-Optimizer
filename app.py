"""Streamlit dashboard for the multi-echelon inventory optimization tool.

Run with: ``streamlit run app.py``
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from src.data_model import Network, generate_synthetic_network
from src.optimizer import optimize_network, policies_to_dataframe, total_network_cost_per_day
from src.simulation import build_baseline_policies, build_optimized_policies, run_simulation
from src.visualization import cost_breakdown, fill_rate_by_node, inventory_over_time, network_diagram

st.set_page_config(page_title="Multi-Echelon Inventory Optimizer", layout="wide")


@st.cache_data(show_spinner=False)
def _generate_network(
    seed: int,
    n_stores: int,
    demand_mean_low: float,
    demand_mean_high: float,
    demand_cv: float,
    supplier_lt: float,
    dc_lt: float,
    store_lt: float,
    holding_rate: float,
    stockout_mult: float,
) -> Network:
    return generate_synthetic_network(
        seed=seed,
        n_stores=n_stores,
        store_demand_mean_range=(demand_mean_low, demand_mean_high),
        store_demand_cv=demand_cv,
        supplier_lead_time=supplier_lt,
        dc_lead_time=dc_lt,
        store_lead_time=store_lt,
        holding_cost_rate_annual=holding_rate,
        stockout_cost_multiplier=stockout_mult,
    )


@st.cache_data(show_spinner=False)
def _run_full_pipeline(
    _network: Network,
    target_service_level: float,
    review_period_days: float,
    optimize_sl: bool,
    sim_days: int,
    sim_seed: int,
):
    node_policies = optimize_network(
        _network,
        target_service_level=None if optimize_sl else target_service_level,
        review_period_days=review_period_days,
        optimize_service_levels=optimize_sl,
    )
    optimized_sim_policies = build_optimized_policies(node_policies)
    baseline_sim_policies = build_baseline_policies(_network, review_period_days)

    optimized_result = run_simulation(
        _network, optimized_sim_policies, days=sim_days, review_period_days=review_period_days, seed=sim_seed
    )
    baseline_result = run_simulation(
        _network, baseline_sim_policies, days=sim_days, review_period_days=review_period_days, seed=sim_seed
    )
    return node_policies, optimized_result, baseline_result


st.title("Multi-Echelon Inventory Optimization")
st.caption(
    "Supplier -> Distribution Centers -> Retail Stores | Safety-stock optimization and "
    "period-based simulation, optimized base-stock policy vs. a naive fixed-quantity baseline."
)

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
st.sidebar.header("Network Data")
data_source = st.sidebar.radio("Data source", ["Synthetic", "Upload CSV"], horizontal=True)

if data_source == "Upload CSV":
    uploaded = st.sidebar.file_uploader("Network CSV", type="csv")
    if uploaded is not None:
        network = Network.from_csv(uploaded.getvalue().decode("utf-8"))
    else:
        st.sidebar.info("Upload a CSV with columns matching Network.to_csv(), or switch to Synthetic.")
        network = _generate_network(42, 4, 20.0, 60.0, 0.3, 7.0, 4.0, 2.0, 0.25, 4.0)
else:
    seed = st.sidebar.number_input("Random seed", min_value=0, max_value=10_000, value=42, step=1)
    n_stores = st.sidebar.slider("Number of stores", min_value=2, max_value=10, value=4, step=1)
    demand_mean_range = st.sidebar.slider("Store daily demand mean range", 5.0, 150.0, (20.0, 60.0))
    demand_cv = st.sidebar.slider("Demand coefficient of variation", 0.05, 1.0, 0.3, step=0.05)
    supplier_lt = st.sidebar.slider("Supplier lead time (days)", 1.0, 21.0, 7.0)
    dc_lt = st.sidebar.slider("DC lead time (days)", 1.0, 14.0, 4.0)
    store_lt = st.sidebar.slider("Store lead time (days)", 0.5, 7.0, 2.0)
    holding_rate = st.sidebar.slider("Annual holding cost rate", 0.05, 0.60, 0.25, step=0.05)
    stockout_mult = st.sidebar.slider("Stockout cost multiplier", 1.0, 10.0, 4.0, step=0.5)

    network = _generate_network(
        seed, n_stores, demand_mean_range[0], demand_mean_range[1], demand_cv,
        supplier_lt, dc_lt, store_lt, holding_rate, stockout_mult,
    )

st.sidebar.header("Policy Parameters")
optimize_sl = st.sidebar.checkbox(
    "Derive service level from cost trade-off (critical ratio)", value=False,
    help="If checked, ignores the target service level below and instead picks each "
    "node's cost-minimizing service level from its holding vs. stockout cost ratio.",
)
target_service_level = st.sidebar.slider(
    "Target service level", 0.80, 0.999, 0.95, step=0.005, disabled=optimize_sl, format="%.3f"
)
review_period_days = st.sidebar.number_input("Review period (days)", min_value=1.0, max_value=14.0, value=1.0, step=1.0)

st.sidebar.header("Simulation")
sim_days = st.sidebar.slider("Simulation horizon (days)", 30, 365, 365, step=5)
sim_seed = st.sidebar.number_input("Simulation seed", min_value=0, max_value=10_000, value=123, step=1)

# ---------------------------------------------------------------------------
# Compute
# ---------------------------------------------------------------------------
node_policies, optimized_result, baseline_result = _run_full_pipeline(
    network,
    target_service_level,
    float(review_period_days),
    optimize_sl,
    sim_days,
    sim_seed,
)

policy_df = policies_to_dataframe(node_policies)
total_theoretical_cost = total_network_cost_per_day(node_policies)

# ---------------------------------------------------------------------------
# Network overview
# ---------------------------------------------------------------------------
col_net, col_table = st.columns([1, 1.2])
with col_net:
    metric_map = {nid: p.safety_stock for nid, p in node_policies.items()}
    st.plotly_chart(network_diagram(network, metric_map, "Safety Stock"), width="stretch")
with col_table:
    st.subheader("Computed Policies")
    display_cols = [
        "node_id", "service_level", "safety_stock", "reorder_point",
        "order_up_to_level", "expected_total_cost_per_day", "fill_rate_estimate",
    ]
    st.dataframe(
        policy_df[display_cols].style.format(
            {
                "service_level": "{:.1%}",
                "safety_stock": "{:.1f}",
                "reorder_point": "{:.1f}",
                "order_up_to_level": "{:.1f}",
                "expected_total_cost_per_day": "${:.2f}",
                "fill_rate_estimate": "{:.1%}",
            }
        ),
        hide_index=True,
        width="stretch",
    )
    st.caption(f"Theoretical total cost across the network: **${total_theoretical_cost:,.2f} / day**")

# ---------------------------------------------------------------------------
# KPI comparison
# ---------------------------------------------------------------------------
st.subheader(f"Optimized vs. Naive Baseline — {sim_days}-Day Simulation")

opt_summary = optimized_result.summary
base_summary = baseline_result.summary

k1, k2, k3, k4 = st.columns(4)
k1.metric(
    "Network fill rate (optimized)",
    f"{optimized_result.network_fill_rate:.1%}",
    delta=f"{(optimized_result.network_fill_rate - baseline_result.network_fill_rate):+.1%} vs. baseline",
)
k2.metric(
    "Total cost / day (optimized)",
    f"${optimized_result.total_cost / sim_days:,.2f}",
    delta=f"{(optimized_result.total_cost - baseline_result.total_cost) / sim_days:+,.2f} vs. baseline",
    delta_color="inverse",
)
k3.metric("Naive baseline fill rate", f"{baseline_result.network_fill_rate:.1%}")
k4.metric("Naive baseline cost / day", f"${baseline_result.total_cost / sim_days:,.2f}")

# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------
c1, c2 = st.columns(2)
with c1:
    st.plotly_chart(
        fill_rate_by_node(opt_summary, base_summary, target_service_level if not optimize_sl else 0.95),
        width="stretch",
    )
with c2:
    st.plotly_chart(cost_breakdown(opt_summary, base_summary), width="stretch")

st.subheader("Inventory Over Time")
node_ids = list(network.nodes.keys())
selected_node = st.selectbox("Node", node_ids, index=node_ids.index("STORE_1") if "STORE_1" in node_ids else 0)
rop = node_policies[selected_node].reorder_point
st.plotly_chart(
    inventory_over_time(optimized_result.daily, baseline_result.daily, selected_node, reorder_point=rop),
    width="stretch",
)

with st.expander("Per-node simulation summary (optimized)"):
    st.dataframe(opt_summary, hide_index=True, width="stretch")
with st.expander("Per-node simulation summary (naive baseline)"):
    st.dataframe(base_summary, hide_index=True, width="stretch")
with st.expander("Download network as CSV"):
    st.code(network.to_csv(), language="csv")
    st.download_button("Download CSV", network.to_csv(), file_name="network.csv", mime="text/csv")

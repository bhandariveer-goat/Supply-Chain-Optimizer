# Multi-Echelon Inventory Optimizer

A portfolio project: an inventory optimization engine and Streamlit dashboard
for a 3-tier supply chain (**supplier -> distribution centers -> retail
stores**). It computes safety stock, reorder points, and base-stock levels
under demand and lead-time uncertainty, then validates the policy with a
365-day period-based simulation against a naive fixed-quantity baseline.

![Dashboard screenshot placeholder](docs/screenshot.png)
*(Run `streamlit run app.py` and drop a screenshot at `docs/screenshot.png`
to replace this placeholder.)*

## Why this exists

Most inventory "optimization" demos size a single warehouse in isolation.
Real supply chains are networks: a stockout risk at a store is really a
function of demand variability *and* whatever slack (or lack of it) exists
upstream at the DC and supplier. This project treats the network as a
network — propagating demand variability upstream, computing policies tier
by tier, and simulating the actual multi-echelon dynamics (a DC stockout
throttles every store below it) rather than assuming infinite upstream
supply.

## Project Structure

```
.
├── app.py                  # Streamlit dashboard entry point
├── src/
│   ├── data_model.py        # Node/Network dataclasses + synthetic data generator
│   ├── optimizer.py         # Safety stock, reorder point, base-stock math
│   ├── simulation.py        # Period-based multi-echelon simulation engine
│   └── visualization.py     # Plotly chart builders
├── tests/
│   ├── test_optimizer.py    # Unit tests verified against hand-computed values
│   └── test_simulation.py   # Simulation smoke tests
├── data/                    # Sample / uploaded CSV networks
├── requirements.txt
└── .gitignore
```

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# Run the test suite
pytest tests/ -v

# Launch the dashboard
streamlit run app.py
```

The app opens at `http://localhost:8501`. Everything is reactive — sidebar
changes recompute the network, policies, and simulation immediately.

## Data Model

The network is a tree: **1 supplier -> 2 DCs -> N retail stores** (N ≥ 2,
configurable). Each node carries:

| Field | Meaning |
|---|---|
| `lead_time_days` / `lead_time_std_days` | Mean and std dev of replenishment lead time from its parent |
| `holding_cost_per_unit_day` | Cost to carry one unit of inventory for one day |
| `stockout_cost_per_unit` | Penalty per unit of unmet demand (lost sale / backorder cost) |
| `demand_mean` / `demand_std` | Mean and std dev of **external customer demand**, meaningful only at stores |

Only stores face independent, exogenous customer demand — the supplier and
DCs face *derived* demand (see propagation below). Data can be generated
synthetically with a fixed seed (`src/data_model.py:generate_synthetic_network`)
or uploaded as CSV via the dashboard sidebar (schema = `Network.to_csv()` output).
A ready-made example is checked in at `data/sample_network.csv` — upload it
in the sidebar to try the "Upload CSV" data source.

## Methodology

### 1. Safety stock

Safety stock exists to absorb demand uncertainty *during the replenishment
lead time* — the window in which you can't react to a stockout because a
new order is already in flight. For a target cycle service level `SL`
(the probability of not stocking out during a lead time), the safety
stock is:

```
z  = Φ⁻¹(SL)                      # standard-normal quantile, e.g. SL=0.95 -> z≈1.645
SS = z * σ_LT
```

`σ_LT` is the standard deviation of demand *aggregated over the lead
time*, not the daily demand std dev — this is the detail most back-of-
envelope calculations get wrong. When lead time itself is stochastic, both
sources of uncertainty combine:

```
σ_LT = sqrt(L * σ_d²  +  μ_d² * σ_L²)
```

which collapses to the textbook `σ_LT = σ_d * sqrt(L)` when lead time is
deterministic (`σ_L = 0`). Implemented in
[`src/optimizer.py`](src/optimizer.py)'s `demand_over_lead_time` and
`safety_stock`.

### 2. Reorder point & base-stock (order-up-to) policy

```
ROP = μ_d * L + SS
S   = μ_d * (L + R) + SS      # base-stock level under periodic review, period R
```

The dashboard/simulation use the **base-stock (order-up-to) policy**: each
review period, a node orders enough to bring its inventory position
(on-hand + on-order) up to `S`. This is the natural periodic-review
analogue of a continuous-review `(ROP, Q)` system and is what the
optimizer solves for at every node.

### 3. Multi-echelon demand propagation (risk pooling)

Only stores generate independent customer demand. A DC's derived demand is
the sum of its stores' orders; the supplier's derived demand is the sum of
its DCs'. Under the standard independence assumption, **means add and
variances add**:

```
μ_parent = Σ μ_child
σ_parent = sqrt(Σ σ_child²)
```

This is the mechanism behind **risk pooling**: aggregating independent,
variable demand streams produces a *relatively* less variable combined
stream (the coefficient of variation shrinks as more streams are pooled).
It's why centralizing safety stock upstream is often cheaper than holding
it at every downstream location. `src/optimizer.py:propagate_demand`
implements this bottom-up walk over the network tree, and
`tests/test_optimizer.py::TestDemandPropagation::test_pooling_reduces_relative_variability`
verifies the effect directly.

### 4. Cost-minimizing service level (newsvendor critical ratio)

Service level isn't free — more safety stock means more holding cost, less
means more stockout cost. Enabling "derive service level from cost
trade-off" in the sidebar solves each node's service level from the
classic newsvendor critical ratio:

```
CR = Cu / (Cu + Co)
z  = Φ⁻¹(CR)
```

where `Cu` is the stockout cost per unit and `Co` is approximated as the
cost of holding one excess unit for one lead-time-length cycle
(`holding_cost_per_unit_day * lead_time_days`). This is the theoretically
cost-minimizing service level for that node in isolation, and is what
`src/optimizer.py:optimal_service_level` computes.

Expected holding and stockout cost per node are then estimated using the
**standard normal loss function** `L(z) = φ(z) − z·(1 − Φ(z))`, which gives
the expected shortage per replenishment cycle (`E[shortage] = σ_LT * L(z)`)
— the standard tool for converting a service level into an expected-cost
figure without a full simulation.

## Simulation

`src/simulation.py` runs a period-based (daily by default) simulation over
a configurable horizon (default 365 days):

1. **Arrivals** — pipeline orders scheduled to land today are added to
   on-hand inventory.
2. **Customer demand** — each store draws a random daily demand
   (`Normal(μ, σ)`, clipped at 0) and fulfills it from on-hand stock;
   unmet demand is a lost sale, tracked for fill rate.
3. **Ordering, bottom-up** — stores, then DCs, then the supplier compute
   their inventory position and place a replenishment order per their
   policy. Critically, **a child's order is filled from the parent's
   actual on-hand inventory**, not an infinite upstream supply — so a DC
   stockout throttles every store below it, and that propagates into the
   simulated fill rates and costs exactly as it would on a real shop floor.
4. **Cost accounting** — holding cost accrues on end-of-day on-hand
   inventory; stockout cost accrues on unmet demand, at every tier.

Two policies are compared, built from the same network:

- **Optimized** (`build_optimized_policies`): the base-stock levels `S`
  computed by the optimizer.
- **Naive baseline** (`build_baseline_policies`): a fixed-quantity `(Q,
  ROP)` policy with **zero safety stock** — reorder point set to mean
  demand over lead time only, fixed order quantity equal to mean demand
  over one review period. This mirrors a common real-world anti-pattern:
  sizing replenishment off the average and ignoring variability entirely.

## Dashboard

`streamlit run app.py` gives you:

- **Sidebar controls** — synthetic data generation (seed, store count,
  demand parameters, lead times, holding/stockout cost assumptions) or CSV
  upload; target service level (or cost-optimized service level);
  review period; simulation horizon and seed.
- **Network diagram** (Plotly) — the 3-tier tree, node size/hover keyed to
  computed safety stock.
- **Computed policy table** — service level, safety stock, ROP,
  order-up-to level, and expected cost per node.
- **KPI comparison** — network fill rate and cost/day, optimized vs.
  baseline, with deltas.
- **Fill rate by node**, **cost breakdown by node** (holding vs. stockout,
  grouped by policy), and **inventory-over-time** for any selected node —
  all optimized vs. baseline, side by side.

## Results Summary

With the default synthetic network (seed 42, 4 stores, 95% target service
level, 365-day simulation), the optimized base-stock policy consistently:

- Hits a **store fill rate close to the 95% target**, versus a naive
  fixed-quantity baseline that runs meaningfully below target because it
  carries no safety stock against demand variability.
- Trades a **higher holding cost** for a **much lower stockout cost** than
  the baseline — the net effect is a lower (or comparable) total cost per
  day once stockout penalties are accounted for, because the baseline's
  stockouts are expensive relative to the marginal cost of extra safety
  stock.
- Demonstrates **risk pooling** at the DCs: each DC's demand coefficient of
  variation is lower than any individual store's, so its *relative* safety
  stock burden is lower than the sum of what its stores would need if
  optimized independently.

Exact numbers depend on the sidebar parameters (demand variability, cost
ratios, service level target) — regenerate the dashboard and read the KPI
row and cost-breakdown chart for the current configuration.

## Testing

`tests/test_optimizer.py` verifies the core math against hand-computed
values (e.g. `z(0.95) ≈ 1.6449`, `SS = z·σ√L` for known inputs, the
newsvendor critical ratio, and the variance-pooling identity at a DC).
`tests/test_simulation.py` smoke-tests the simulation engine and checks
that the optimized policy achieves a fill rate at least as good as the
naive baseline under demand variability.

```bash
pytest tests/ -v
```

## Extending

- Swap the demand distribution (e.g. negative binomial for intermittent
  demand) in `src/simulation.py`'s customer-demand draw.
- Add a `NodeType.SUPPLIER`-level capacity constraint to model production
  limits rather than an uncapacitated outside source.
- Replace the per-node critical-ratio heuristic with a joint network-wide
  cost minimization (e.g. via `scipy.optimize`) over all service levels
  simultaneously.

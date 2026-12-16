# Personalized Weekly Grocery Basket Optimization (Lidl Receipts MILP)

## 1. Problem Definition

Household grocery planning involves balancing cost against nutrition and personal eating habits. The classical Stigler diet problem minimizes cost subject to nutritional bounds, but often produces unrealistic menus (e.g., buying only a single bulk staple) and ignores packaging constraints and individual preferences.

This project solves a **personalized weekly grocery basket problem** grounded in real purchase history and retail catalog data:

- **Real Inputs:** 43 Lidl Plus receipt screenshots (`receipts/`) provide historical purchases, buying frequencies, and weekly spending, while Lidl's daily price list (`preturiZilniceLidl.pdf`, 2,582 items) supplies current prices and pack sizes.
- **Goal:** Choose a weekly shopping basket (whole packs for packaged goods, and 0.25 kg increments for loose `per kg` goods) that **minimizes total weekly cost** while:
  1. Keeping total weight in each of **12 food groups** (`vegetables`, `fruit`, `meat`, `cold_cuts`, `fish`, `eggs`, `cheese`, `milk`, `starches`, `ready_meals`, `snacks`, `drinks`) within configured `[min, max]` kg/week bounds (`data/settings.toml`).
  2. Including at least $F$ packs/week of **favourite** items (packaged products bought on $\ge 2$ receipts) so the plan remains realistic and aligned with the buyer's habits.
  3. Capping each item's quantity by historical buying frequency (at least 1 pack, or `loose_max` kg for loose items) to preserve variety.
  4. Excluding disliked products (`liked != "yes"`) and passing through unoptimized `extras` (coffee, spices, water, etc.) at their historical weekly cost.

---

## 2. LP / MILP System

### Sets and Parameters
- $I$: Set of eligible food items ($|I| = 132$ in the current dataset: 111 packaged, 21 loose `per kg`).
- $G$: Set of 12 planned food groups in `data/settings.toml`.
- $I_g \subseteq I$: Items belonging to food group $g \in G$.
- $\mathcal{F} \subseteq I$: Favourite items (non-loose items appearing on $\ge 2$ receipts; $|\mathcal{F}| = 24$).
- $c_i > 0$: Cost per decision unit of item $i$ (lei per pack, or lei per $\Delta = 0.25\text{ kg}$ step for loose items).
- $w_i > 0$: Weight per decision unit of item $i$ in kg ($\text{grams}_i / 1000$ per pack, or $0.25\text{ kg}$ per step for loose items).
- $u_i \in \mathbb{Z}_{\ge 1}$: Upper bound on item $i$ per week:
  $$u_i = \begin{cases} \operatorname{round}(\text{loose\_max} / 0.25) & \text{if item } i \text{ is loose (`per kg`)}, \\ \max\bigl(1,\, \lceil \text{usual\_packs\_per\_week}_i \rceil\bigr) & \text{otherwise.} \end{cases}$$
- $L_g, U_g$: Minimum and maximum weekly weight (kg) for group $g \in G$.
- $F$: Minimum weekly favourite packs required ($F = 10$ in `data/settings.toml`).

### Decision Variables
$$x_i \in \mathbb{Z}, \quad 0 \le x_i \le u_i \qquad \forall i \in I$$
where $x_i$ is the number of packs (or 0.25 kg steps) of item $i$ bought per week.

### Mixed-Integer Linear Program (MILP)
$$\begin{aligned}
\min_{x} \quad & \sum_{i \in I} c_i x_i \\
\text{subject to} \quad & L_g \le \sum_{i \in I_g} w_i x_i \le U_g && \forall g \in G \quad \text{(food-group bounds)} \\
& \sum_{i \in \mathcal{F}} x_i \ge F && \text{(minimum favourite packs)} \\
& x_i \in \{0, 1, \dots, u_i\} && \forall i \in I \quad \text{(integrality \& variety bounds)}
\end{aligned}$$

### LP Relaxation and Shadow Prices
Because dual variables (shadow prices) are not defined for integer programs, the system also solves the **continuous LP relaxation** obtained by replacing $x_i \in \mathbb{Z}$ with $0 \le x_i \le u_i,\; x_i \in \mathbb{R}$. The dual variable $\pi_g$ attached to the lower-bound constraint $\sum_{i \in I_g} w_i x_i \ge L_g$ gives the marginal cost (`+1 kg costs`) of increasing group $g$'s minimum requirement by 1 kg.

---

## 3. Implementation

The project is packaged as `lidl-receipts` (Python $\ge 3.12$) under `src/lidl_receipts/` in three modular stages:

1. **Receipt OCR & Parsing (`ocr.py`, `parser.py`, `__init__.py`):**
   - Uses Apple's local **Vision** and **Quartz** frameworks (`VNRecognizeTextRequest`) on macOS to extract text in overlapping horizontal tiles, splitting only across the widest vertical whitespace gap so lines are never cut.
   - `parse()` slices items between `Cod Fiscal` and `TOTAL`, fixes OCR character lookalikes, validates every VAT rate line and item sum against `TOTAL`, infers unitemized `0.50 lei` SGR bottle deposits on `0%` VAT receipts, and retries with alternate tile heights if any sum disagrees.
2. **Catalog Extraction & Product Matching (`catalog.py`, `products.py`):**
   - `read_catalog()` parses Lidl's daily price list PDF (`preturiZilniceLidl.pdf`) with **PyMuPDF** and extracts pack sizes in grams/ml.
   - `match()` links receipt items to catalog rows using token coverage, **RapidFuzz** similarity, and price closeness, combined with manual overrides in `data/matches.csv`. It outputs 189 aggregated products (158 food) to `data/products.csv` while preserving user `liked` flags.
3. **Optimization & Reporting (`plan.py`):**
   - `load_foods()` merges `data/products.csv`, `data/foods.csv` (food-group mapping and weight overrides such as drained weight), and the PDF catalog into 132 decision variables.
   - `solve()` builds and solves both the **MILP** and its **LP relaxation** via **PuLP** using the **HiGHS** solver (`pulp.HiGHS`).
   - Outputs the optimal basket to `data/plan.csv` (26 chosen items costing **134.02 lei/week**, plus **31.16 lei/week** in `extras` = **165.17 lei/week** vs. **188.36 lei/week** historical spend), prints group shadow prices, and runs a parametric sweep over $F \in \{0, 2, \dots, 16\}$ to quantify the cost of favourite preferences.

---

## 4. Tests and Verification

The test suite (`pytest`, **44/44 passing**) validates each stage of the pipeline:

| Test File | Scope & Verification Method |
|---|---|
| `tests/test_plan.py` (7 tests) | Verifies `solve()` against **exhaustive brute-force enumeration** over all feasible integer baskets for $F \in \{0, 2, 4\}$; verifies LP relaxation shadow prices against analytical marginal costs; checks infeasibility diagnostics (`NoPlan`); tests `load_foods()` filtering/bounds; verifies that the real `data/settings.toml` produces a feasible optimal plan within all group bounds. |
| `tests/test_products.py` (17 tests) | Verifies pack-size parsing (`2,3kg`, `3x120g`, `6x330ml`, `per kg`), fuzzy catalog matching (`ok`, `price differs`, `check`), manual override precedence, receipt counting, and `liked` persistence across reruns. |
| `tests/test_receipts.py` (20 tests) | Compares OCR + parser output against hand-transcribed ground truth for 4 sample receipts (`IMG_5181`, `5186`, `5187`, `5188`); tests synthetic tall-receipt tiling, OCR noise/VAT fixes, and discount/deposit handling; verifies that **all 43 receipts in `receipts/` add up with zero warnings**. |

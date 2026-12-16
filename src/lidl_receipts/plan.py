"""Find the cheapest weekly basket that covers every food group."""

import csv
import math
import sys
import tomllib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import pulp

from .catalog import NON_FOOD, read_catalog
from .products import CATALOG
from .products import OUTPUT as PRODUCTS

FOODS = Path("data/foods.csv")
SETTINGS = Path("data/settings.toml")
OUTPUT = Path("data/plan.csv")
LOOSE_STEP = 0.25  # kg; loose products are planned in steps of this size


class NoPlan(Exception):
    """The settings contradict each other."""


@dataclass(frozen=True)
class Food:
    name: str
    size: str
    group: str
    price: float  # per pack, or per step for loose products
    kg: float
    most: int  # packs or steps per week
    favourite: bool = False
    bought: bool = False

    @property
    def loose(self) -> bool:
        return self.size == "per kg"


@dataclass
class Plan:
    packs: dict[Food, float]
    cost: float
    marginal: dict[str, float]  # group -> lei for one more kg


def _read(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def load_foods(loose_max: float) -> tuple[list[Food], dict[str, float], list[str]]:
    """Foods to choose from, current weekly spending by group, and problems."""
    products = {(r["product"], r["size"]): r for r in _read(PRODUCTS)}
    catalog = {(p.name, p.size): p for p in read_catalog(CATALOG)}
    foods: list[Food] = []
    spending: dict[str, float] = defaultdict(float)
    no_size = 0

    rows = _read(FOODS)
    for row in rows:
        key = (row["product"], row["size"])
        bought = products.get(key)
        if bought:
            spending[row["group"]] += float(bought["spent_per_week"])
            price = float(bought["price"])
            grams = row["grams"] or bought["grams"]
            usual = float(bought["quantity_per_week"])
        elif key in catalog:
            price = float(catalog[key].price)
            grams = row["grams"] or catalog[key].grams
            usual = 0.0
        else:
            raise ValueError(f"{FOODS}: {key} is in neither the receipts nor the PDF")
        if row["group"] == "extras" or (bought and bought["liked"] != "yes"):
            continue
        if not grams:
            no_size += 1
            continue
        step = LOOSE_STEP if row["size"] == "per kg" else 1
        foods.append(
            Food(
                name=row["product"],
                size=row["size"],
                group=row["group"],
                price=price * step,
                kg=float(grams) / 1000 * step,
                # One pack of anything, more only if you usually buy more.
                most=round(loose_max / step) if step != 1 else max(1, math.ceil(usual)),
                favourite=bool(bought) and int(bought["receipts"]) >= 2,
                bought=bool(bought),
            )
        )

    problems = []
    if no_size:
        problems.append(f"{no_size} foods have no pack size and were left out (add grams in {FOODS})")
    grouped = {(row["product"], row["size"]) for row in rows}
    for key, bought in products.items():
        if bought["category"] not in NON_FOOD and key not in grouped:
            problems.append(f"{key[0]} ({key[1] or 'no size'}) has no group yet (add it to {FOODS})")
    return foods, dict(spending), problems


def solve(foods: list[Food], groups: dict[str, dict], favourites: float) -> Plan:
    cost, packs, _ = _solve(foods, groups, favourites, whole_packs=True)
    # Shadow prices only exist without the whole-pack rule (the LP relaxation).
    _, _, marginal = _solve(foods, groups, favourites, whole_packs=False)
    return Plan(packs, cost, marginal)


def _solve(foods, groups, favourites, whole_packs):
    model = pulp.LpProblem("weekly_basket", pulp.LpMinimize)
    x = {
        food: model.add_variable(
            f"x{i}",
            lowBound=0,
            upBound=food.most,
            cat="Integer" if whole_packs else "Continuous",
        )
        for i, food in enumerate(foods)
    }
    model += pulp.lpSum(food.price * x[food] for food in foods)
    for group, limit in groups.items():
        kg = pulp.lpSum(food.kg * x[food] for food in foods if food.group == group)
        model += kg >= limit["min"], f"{group}_min"
        model += kg <= limit["max"], f"{group}_max"
    liked = pulp.lpSum(x[f] for f in foods if f.favourite and not f.loose)
    model += liked >= favourites, "favourites"

    result = model.solve(pulp.HiGHS(msg=False))
    if result.status_str != "Optimal":
        raise NoPlan(_explain(foods, groups))
    packs = {food: x[food].value() for food in foods if x[food].value() > 1e-6}
    if whole_packs:
        packs = {food: round(n) for food, n in packs.items()}
        marginal = {}
    else:
        marginal = {g: model.get_constraint_by_name(f"{g}_min").pi or 0.0 for g in groups}
    return pulp.value(model.objective), packs, marginal


def _explain(foods: list[Food], groups: dict[str, dict]) -> str:
    for group, limit in groups.items():
        available = sum(f.kg * f.most for f in foods if f.group == group)
        if available < limit["min"]:
            return f"{group}: needs {limit['min']} kg, only {available:.2f} kg available"
    return "the limits can't all be met; try fewer favourites or wider groups"


def main() -> int:
    settings = tomllib.loads(SETTINGS.read_text(encoding="utf-8"))
    groups = settings["groups"]
    foods, spending, problems = load_foods(settings["loose_max"])
    try:
        plan = solve(foods, groups, settings["favourites"])
    except NoPlan as error:
        print(f"No plan possible: {error}", file=sys.stderr)
        return 1

    with OUTPUT.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["group", "product", "size", "packs", "kg", "cost", "bought_before"])
        for group in groups:
            for food, packs in plan.packs.items():
                if food.group == group:
                    writer.writerow(
                        [group, food.name, food.size, "" if food.loose else packs,
                         f"{packs * food.kg:.3f}", f"{packs * food.price:.2f}",
                         "yes" if food.bought else "no"]
                    )

    print(f"{'':2}{'Weekly basket':<50}{'packs':>7}{'kg':>7}{'lei':>9}")
    for group in groups:
        chosen = [(f, n) for f, n in plan.packs.items() if f.group == group]
        print(f"\n{group}")
        for food, packs in chosen:
            mark = "*" if food.favourite else "" if food.bought else "+"
            amount = "loose" if food.loose else packs
            print(f"{mark:2}{food.name[:48]:<50}{amount:>7}{packs * food.kg:>7.2f}{packs * food.price:>9.2f}")
    print("\n* bought on 2+ receipts   + new, from the price list")

    print(f"\n{'Lei per week':<16}{'now':>9}{'plan':>9}{'+1 kg costs':>14}")
    planned = {g: sum(f.price * n for f, n in plan.packs.items() if f.group == g) for g in groups}
    for group in groups:
        print(f"{group:<16}{spending.get(group, 0):>9.2f}{planned[group]:>9.2f}{plan.marginal[group]:>14.2f}")
    extras = spending.get("extras", 0)
    print(f"{'extras (as now)':<16}{extras:>9.2f}{extras:>9.2f}")
    print(f"{'TOTAL':<16}{sum(spending.values()):>9.2f}{plan.cost + extras:>9.2f}")

    print("\nPrice of your favourites (packs per week -> total lei)")
    for favourites in range(0, 17, 2):
        try:
            cost = solve(foods, groups, favourites).cost + extras
        except NoPlan:
            print(f"{favourites:>4}  not possible")
            break
        print(f"{favourites:>4}  {cost:.2f}")
    if problems:
        print("\nNotes\n  " + "\n  ".join(problems))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

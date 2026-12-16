import itertools
import tomllib

import pytest

from lidl_receipts import plan
from lidl_receipts.plan import Food, NoPlan, load_foods, solve


def food(name, group, price, kg, most=1, favourite=False):
    return Food(name, "", group, price, kg, most, favourite, favourite)


FOODS = [
    food("rice", "starches", 7, 1.0),
    food("bread", "starches", 4, 0.5, most=2, favourite=True),
    food("pasta", "starches", 3.8, 0.5, favourite=True),
    food("milk", "milk", 4.4, 1.0, most=2, favourite=True),
    food("yogurt", "milk", 1.9, 0.14, most=3),
]
GROUPS = {"starches": {"min": 1.2, "max": 2.0}, "milk": {"min": 1.1, "max": 2.5}}


@pytest.mark.parametrize("favourites", [0, 2, 4])
def test_finds_the_cheapest_basket(favourites):
    def allowed(counts):
        liked = sum(n for f, n in zip(FOODS, counts) if f.favourite)
        totals = {
            group: sum(f.kg * n for f, n in zip(FOODS, counts) if f.group == group)
            for group in GROUPS
        }
        return liked >= favourites and all(
            limit["min"] <= totals[g] <= limit["max"] for g, limit in GROUPS.items()
        )

    every_basket = itertools.product(*(range(f.most + 1) for f in FOODS))
    cheapest = min(
        sum(f.price * n for f, n in zip(FOODS, counts))
        for counts in every_basket
        if allowed(counts)
    )
    result = solve(FOODS, GROUPS, favourites)
    assert result.cost == pytest.approx(cheapest)
    assert sum(f.price * n for f, n in result.packs.items()) == pytest.approx(cheapest)


def test_marginal_cost_comes_from_the_relaxed_model():
    # The last kg of starches is rice, the cheapest per kg that isn't used up.
    groups = {"starches": {"min": 0.8, "max": 2.0}}
    foods = [f for f in FOODS if f.group == "starches"]
    assert solve(foods, groups, 0).marginal["starches"] == pytest.approx(7)


def test_impossible_group_is_named():
    with pytest.raises(NoPlan, match="milk: needs 9 kg"):
        solve(FOODS, {**GROUPS, "milk": {"min": 9, "max": 10}}, 0)


@pytest.fixture
def files(tmp_path, monkeypatch):
    header = "product,category,size,grams,price,receipts,quantity_per_week,spent_per_week,liked\n"
    (tmp_path / "products.csv").write_text(
        header
        + "Cola,Bauturi,2l,2000,3.99,16,2.7,10.4,yes\n"
        + "Salam,Mezeluri,100g,100,5.99,1,0.1,0.5,no\n"
        + "Popcorn,Dulciuri si snackuri,,,3.99,2,0.4,1.1,yes\n"
        + "Nou,Lactate,1l,1000,4.00,1,0.1,0.4,yes\n"
        + "Sapun,Cosmetice,1l,1000,4.89,1,0.1,0.4,yes\n"
    )
    (tmp_path / "foods.csv").write_text(
        "group,product,size,grams\ndrinks,Cola,2l,\ncold_cuts,Salam,100g,\n"
        "snacks,Popcorn,,\nvegetables,Morcovi,per kg,\n"
    )
    monkeypatch.setattr(plan, "PRODUCTS", tmp_path / "products.csv")
    monkeypatch.setattr(plan, "FOODS", tmp_path / "foods.csv")


def test_load_foods(files):
    foods, spending, problems = load_foods(loose_max=0.5)
    cola, carrots = foods  # no Salam (not liked), no Popcorn (no pack size)
    assert (cola.most, cola.favourite) == (3, True)
    assert (carrots.kg, carrots.most, carrots.bought) == (0.25, 2, False)
    assert carrots.price == pytest.approx(2.99 / 4)
    assert spending["cold_cuts"] == 0.5
    assert len(problems) == 2
    assert "1 foods have no pack size" in problems[0]
    assert problems[1].startswith("Nou (1l) has no group yet")


def test_current_settings_have_a_plan():
    settings = tomllib.loads(plan.SETTINGS.read_text(encoding="utf-8"))
    foods, _, problems = load_foods(settings["loose_max"])
    result = solve(foods, settings["groups"], settings["favourites"])
    for group, limit in settings["groups"].items():
        kg = sum(f.kg * n for f, n in result.packs.items() if f.group == group)
        assert limit["min"] - 1e-6 <= kg <= limit["max"] + 1e-6
    assert not any("no group" in problem for problem in problems)

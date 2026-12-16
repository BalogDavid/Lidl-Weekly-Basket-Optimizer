# lidl-receipts

Extracts the items from Lidl Plus receipt screenshots. OCR runs locally with
Apple's built-in Vision framework: free, offline, no API key. macOS only.

Setup (macOS, Python 3.12+):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Run:

```bash
lidl-receipts                # table, every image in receipts/
lidl-receipts --json         # JSON
lidl-receipts some/image.png # specific images or folders
pytest
```

`lidl-products` combines all receipts with the price list
(`preturiZilniceLidl.pdf`) into `data/products.csv`: one row per product with its
current price, pack size, category and how often you bought it.

- Set `liked` to `no` for products you don't want. It survives a rerun.
- `match` says how the PDF product was found: `ok` (same price), `price differs`,
  `manual`, `not in pdf` (priced from the receipt) or `check` (needs a decision).
- `data/matches.csv` holds the manual decisions. Leave `pdf_name` empty for
  products that aren't in the PDF; `size` (e.g. `400g`) then sets the pack size.

`lidl-plan` finds the cheapest weekly basket and saves it to
`data/plan.csv`. It minimises cost (integer program, HiGHS solver) so that:

- every food group stays between its `min` and `max` in `data/settings.toml`;
- at least `favourites` packs are products you bought on two or more receipts;
- no product exceeds what you usually buy (at least one pack).

"+1 kg costs" is the shadow price from the LP relaxation. `data/foods.csv` gives
each food its group, and also lists basics from the PDF that you can add to or
remove. Its `grams` column overrides the pack size, e.g. the drained weight.

Drop receipt screenshots (PNG, JPG or HEIC) into `receipts/`.

- `ocr.py`: image to text rows. The only macOS-specific file.
- `parser.py`: rows between "Cod Fiscal" and TOTAL to items.
- `catalog.py`: the price list PDF.
- `products.py`: matches receipt items to the price list.
- `plan.py`: the weekly budget model.

Each receipt is checked against its own printed VAT and TOTAL. If something
doesn't add up, the OCR is retried with other settings; if that fails, a warning goes to stderr and the exit code is 1.

Duplicate receipts (same time and number) are skipped.

The app doesn't list SGR bottle deposits, but they are in the TOTAL. When the
difference is a multiple of 0.50 and the receipt has a 0% VAT line, it is
reported as `deposit`.

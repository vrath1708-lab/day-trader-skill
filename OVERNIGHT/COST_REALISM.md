# Cost and small-account realism (Task 5)

Report only. No risk limit, default or setting was changed by this task.

## Audit of the India intraday cost model (`market_costs.py`)

| Charge | Model | Status |
|---|---|---|
| Brokerage | 0.03% a side, capped at INR 20 an order | Matches the Zerodha-style reference the model names. Broker-specific: confirm yours. |
| STT | 0.025% of the sell side | Matches the intraday (non-delivery) rate as I know it. |
| Exchange transaction | 0.00307% of turnover | **Verify.** I believe NSE revised its cash-market charge in Oct 2024 (to about 0.00297%); I could not confirm offline, so it was not changed. The difference is about INR 0.10 on a INR 1 lakh round trip. |
| SEBI fee | INR 10 a crore (0.0001%) | Matches. |
| GST | 18% of brokerage + exchange + SEBI | Matches. |
| Stamp duty | 0.003% of the buy side | Matches the intraday rate. |
| NSE IPFT | not modelled | Small (about INR 10 a crore); leaving it out understates costs by paise. |
| Slippage | **0 bps by default** | **Understates costs.** Real fills on liquid NIFTY names are often 0.05% to 0.10% worse a side. Set `cost_model.rates.slippage_bps` to 5 or 10 in `trader/config.json` for realistic numbers. |

Hand-computed checks now in `tests/test_market_costs.py`: a INR 50,000 round trip (53.48 total, every line item
worked by hand in the test), the INR 20 brokerage cap, and 5 bps slippage a side (103.73 total).

## The main finding: stop width, not account size, decides the cost share

Below the INR 20 brokerage cap (an order under about INR 66,667, which a INR 50,000 account never exceeds without
leverage), every charge is a percentage of the traded value. A round trip costs about 0.106% of the notional at any
size. So:

    cost share of risk  ~  0.106% / (stop as % of price)          (0 slippage)

The earlier explanation that the INR 50 test max loss caused "9 of 10 breakouts left out" was wrong. The table below
gives the same floor for INR 50 and INR 500 max loss. The opening-range midpoint stops on 16 Dec were about 0.3% to 1.2%
of the price, so costs were 9% to 34% of the risk whatever the account size. ETERNAL: stop 0.71%, cost share 14.9%
(the scan's figure, reproduced in `tests/test_cost_floor.py`).

## Minimum stop width where costs fall under 10% of the risk (capital INR 50,000, max loss INR 500 = 1%)

```
price      slippage/side  min stop     shares   notional     costs      share of risk
100        0.00%          1.10%        454      45,400       47.93      9.6%
400        0.00%          1.10%        113      45,200       47.73      9.6%
1500       0.00%          1.10%        30       45,000       47.52      9.6%
4000       0.00%          1.10%        11       44,000       46.45      9.6%
100        0.05%          2.05%        243      24,300       49.55      10.0%
400        0.05%          2.05%        60       24,000       48.93      10.0%
1500       0.05%          2.05%        16       24,000       48.93      10.0%
4000       0.05%          2.05%        6        24,000       48.93      10.0%
100        0.10%          3.05%        163      16,300       49.11      9.9%
400        0.10%          3.05%        40       16,000       48.22      9.9%
1500       0.10%          3.05%        10       15,000       45.20      9.9%
4000       0.10%          3.05%        4        16,000       48.22      9.9%
```

Reading it: with perfect fills, a setup needs a stop of at least about 1.1% of the price before costs drop under a
tenth of the risk. With realistic slippage (0.05% to 0.10% a side) that becomes about 2% to 3%. A 15-minute
opening-range-midpoint stop on a NIFTY 50 stock is usually much tighter than that, so the ORB setup as configured
starts every trade 15% to 40% of a risk unit behind. Wider stops (opening-range low, ATR multiples) or longer
holding periods are the levers; this report does not change them.

Run it yourself: `python3 scripts/cost_floor.py --capital 50000 --max-loss 500 [--watchlist trader/watchlist.json]`.

## Bug fixed on the way

The scanner's ORB cost filter sized shares by max loss alone. With a tight stop and a large max loss that implied a
position bigger than the account, where the INR 20 brokerage cap makes costs look smaller. It now applies the same
position caps as trader-budget (budget, budget x max_position_pct, max order). Regression test:
`tests/test_scanner.py::CostCheckPositionCap`. At INR 500 max loss and 10% the decision could not flip (both figures
were above 10%), but the printed cost share was understated (26% shown against 43% real in the test case).

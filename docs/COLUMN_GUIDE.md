# Momentum_vs_MeanReversion_Filter: column and setting guide

Everything below the two strategy rules is **information only**. Nothing in the technical, strength, risk or trade-plan groups changes which stocks are listed (except the optional switches named in "Switches").

## The two strategies (unchanged rules)
* **Momentum (12-1):** return from 12 months ago to 1 month ago, ranked; top 25 shown, top 10% flagged; NEW/HOLD against last month.
* **Mean reversion:** 1M return in the bottom 10%, 20-day z-score <= -2, RSI(14) <= 30, no news-gap crash; best 20 shown (full-signal first).

## Technical columns (daily candles unless stated)
| Column | Meaning |
|---|---|
| Supertrend (D) | Supertrend(10, 3) on daily candles. **Green** = price above the line (up-trend), **Red** = below (down-trend). Shows the line level and how many days the trend has lasted. |
| RSI(14) D | Wilder RSI on daily closes. Amber at 70 or more (hot), green at 30 or less (oversold). |
| MACD hist (D) | MACD(12,26,9) histogram. Green = above zero, red = below; arrow up = histogram rising vs yesterday, down = falling. |
| Weekly 50 EMA · gap | 50-period EMA of **weekly** closes (week ends Friday; the current week uses the latest price). Value and gap are **green when price is above** it and **red when below**, with the gap in % and in rupees (EMA 2000, price 2200 = green +10% / +Rs 200; price 1800 = red). Needs about 55 weeks of history. |

## Strength columns (Momentum table; Mean Reversion shows quality, sector rank, 52W-high distance, RS)
| Column | Meaning |
|---|---|
| Up months | How many of the last 12 calendar months closed higher. Steady climbs tend to hold better than one big spike. |
| Return/vol | 12-1 return divided by 12-month volatility. |
| vs 52W high | % below the 52-week high (0% = at the high). |
| RS vs Nifty 6M / RS vs sector 6M | Stock's 6M return minus the Nifty 50's / minus the median 6M return of its NSE industry in the Nifty 250. |
| Sector rank | Rank of the stock's industry by median 6M return (1 = strongest). Full table under "Sector strength". |
| Quality | Result from the Business Quality + Financial Health screener, if you ran it (Pass T1+T2 / Pass T1 only / Fails T1). |

## Risk and volume columns
| Column | Meaning |
|---|---|
| Vol 12M, Max DD 12M | Annualised volatility and worst fall from a peak over 12 months. |
| Vol x20d, Up/down vol | Today's volume vs the previous 20-day average; volume on up days divided by volume on down days (last 20 sessions). |
| Delivery % | NSE delivery percentage (today and 5-day average) from the public bhavcopy file. Shows a dash if NSE blocks the download. |
| Risk flags | Results within 7 days, negative headlines in the last 5 days, a gap/jump of 8% or more in the last 10 sessions, RSI 80+, ATR 5%+ of price. Yahoo's calendar and news are patchy for Indian stocks; no flag does not prove no event. |

## Trade-plan columns (use the planner inputs: capital, risk per trade %, max position %)
| Column | Meaning |
|---|---|
| ATR stop | Price minus 2 x ATR(14) (multiplier: `MVMR_ATR_MULT`). |
| Risk/share | The rupee distance from price to the stop. |
| Momentum: Equal-wt qty, Position | Capital x suggested exposure / 25, divided by price. |
| Mean reversion: Qty (risk-sized) | (Capital x risk %) / (price - 8% loss stop), capped by the max position %. |
| Reward:risk | (target - price) / (price - loss stop). Under 1 : 1 means the snap-back target is smaller than the risk. |
| Orders box | BUY = NEW stocks with quantities, SELL = stocks that left the list, assuming you held last month's list. CSV download included. |

## Market banner
GREEN / AMBER / RED from the Nifty 50 (trend, volatility, drawdown, rebound), plus **breadth** (share of the 250 stocks above their 200-day average; AMBER if below `MVMR_BREADTH_MIN`, default 40%) and **India VIX** (AMBER if above `MVMR_VIX_HI`, default 20). Suggested exposure = 12% target volatility divided by the momentum list's recent volatility.

## Switches before a run
* **Quality gate:** keep only Pass T1+T2 stocks in both tables.
* **Confirmed reversals only:** Mean Reversion keeps stocks that closed above yesterday's high or whose RSI turned up.
* **Max per sector:** Momentum skips a stock when its industry already has that many; the next-ranked stock takes the place.

## Backtest and scorecard
* **Backtest** reuses the cached 4-year prices. Momentum: monthly, equal-weight top 25, costs per side (default 30 bps, assumption). Mean reversion: signal at the close, entry at the next close, exits at the 20-day average / RSI above 50 / 8% stop / 10 sessions, up to 10 positions. It also shows how results change with neighbouring settings (a fragile rule swings a lot) and what skipping the last month does. Limits: today's Nifty 250 members only (survivorship bias), about 3 years, no taxes.
* **Scorecard** logs every run's picks and later shows their return since the run date against the Nifty 50. This is the honest out-of-sample test: judge it after many runs.

## Storage, alerts, auto-run (environment variables on Render)
| Setting | Purpose |
|---|---|
| `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` | Keep NEW/HOLD memory, alert baseline and the signal log permanently (run `docs/supabase_setup.sql` once). Without them a local file is used and Render's free disk resets on redeploy. |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Telegram alerts. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `ALERT_EMAIL_TO`, `ALERT_EMAIL_FROM` | Email alerts. |
| `MVMR_SCHEDULE=16:30` | Auto-run on weekdays after that IST time while the instance is awake. On the free tier prefer an external cron (for example cron-job.org) calling `POST /api/mvmr/run`. |
| `MVMR_EXTRAS=0` | Skip delivery %, results dates and news (faster run). |
| `MVMR_SECTOR_CAP`, `MVMR_BREADTH_MIN`, `MVMR_VIX_HI`, `MVMR_ATR_MULT` | Defaults for the options above. |
Alerts fire when: the market state changes, Momentum gets new entries or drops stocks, Mean Reversion gets a new full-signal stock, or a listed stock's Supertrend flips.

## Business Quality screener: banks and NBFCs
* Lenders skip debt-to-equity, ROIC, margins and cash-flow ratios; insurers skip them too; exchanges, depositories, AMCs and brokers use the normal rules.
* Lender-only criteria: **ROA > 1%**, **net interest income growth > 10%** (from Yahoo statements); **gross NPA < 3%, net NPA < 1%, capital adequacy > 15%, net interest margin > 3%** from an optional file you maintain: copy `data_templates/bank_asset_quality.csv` to `data/bank_asset_quality.csv` (or set `BANK_DATA_CSV`) and add one row per bank. Banks without a row show "n/a" for those four and are scored without them.
* Table 3 compares lenders with other lenders and adds **P/B per ROE point**; EV/EBITDA is skipped for them.
* The deep-dive now has a technical snapshot card (Supertrend, RSI, MACD, weekly 50 EMA, ATR, 52-week high).

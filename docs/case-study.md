# Case study and data-quality findings

[← Back to README](../README.md)

Provenance labels used below:
**[reproduced]** recomputed from the versioned data by a test on every push ·
**[recorded]** measured during development; the trace or source file is not in the repository.

## The failure that mattered

**Question:** "Top 3 cities by profit in 2024?"

First run, the query the agent wrote:

```sql
SELECT City, ROUND(SUM(Gross_Profit_SAR),2) AS total_profit
FROM v_sales WHERE substr(Order_Date,1,4)='2024'
GROUP BY City ORDER BY total_profit DESC LIMIT 3
```

Arithmetically correct, analytically misleading: `Gross_Profit_SAR` ignores returns.
152 returned orders in 2024 carried SAR 86,379.95 of profit that never materialised
**[reproduced]**.

The fix was two rules in the tool's schema description (rules 10 and 11 in
`noortrade_agent/tools.py`): compute gross **and** net profit
(`SUM(Gross_Profit_SAR) - SUM(COALESCE(Refund_Amount,0))`) for any profit question, and
report profit erosion when comparing cities, categories or channels.

Second run, same question, same model **[reproduced figures]**:

| City | Gross (SAR) | Net (SAR) | Erosion |
|---|---:|---:|---:|
| Riyadh | 626,047.69 | 548,715.54 | 12.35% |
| Jeddah | 411,502.11 | 337,244.66 | 18.05% |
| Dammam | 194,853.08 | 165,875.38 | 14.87% |

The agent surfaced Jeddah's return problem unprompted. Cost of the upgrade: 865 extra
input tokens, 583 output tokens, 3 seconds **[recorded]**. Model: `claude-sonnet-5`
**[recorded]**; the live demo now runs `claude-haiku-5-5`, and the eval cases
`profit24_en` / `profit24_ar` check whether it still follows rules 10–11.

> When an answer is arithmetically right but analytically incomplete, the defect is in
> the tool description, not the model.

## Data quality: trailing whitespace

The source workbook's `City` and `Channel` columns contained trailing spaces
(`'Riyadh  '` vs `'Riyadh'`), which SQL treats as different values. Uncleaned, the agent
reported Riyadh revenue short by SAR 195,637 **[recorded]** — confidently. The build
strips every text column. The versioned CSVs are the cleaned export, a test asserts
that no text value in them has surrounding whitespace, and the strip in
`scripts/build_db.py` stays as a guard.

## Typical run

2 turns · 1 query · ~6,400 input / ~1,100 output tokens · ~12 s **[recorded, claude-sonnet-5]**.
Every run now writes its exact turns, tokens, cost and latency to the response, the
audit log and `/metrics`.

## Data facts **[reproduced]**

8,020 orders · 2,000 customers · 34 products · 400 returns · 8 cities · 3 channels
(App, Online, Store) · 5 categories · 2022-01-01 to 2024-12-31. 100 customers have no
age; 240 orders have no payment method. Customer names and e-mails were removed from the
export (data minimisation).

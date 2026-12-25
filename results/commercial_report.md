# Commercial report: signal to sequencer gate at scale

> Synthetic data. Costs, capacities and distributions are illustrative inputs chosen by the author. Outputs show how the decision logic behaves. They are not client results, benchmarks or forecasts.

## The five numbers

1. Sendable: 505 contacts at 391 accounts, from 2400 synthetic signal rows.
2. Blocked: 1895 rows (79% of the export) stopped before a sequencer, each with a named gate and reason.
3. Modelled exposure avoided: $17,339 to $137,992 (base $51,811) under the illustrative assumptions in assumptions.json. A range, not savings.
4. Personalisation: 54.3 planned hours by tier versus 101.0 hours if every accepted row got deep personalisation.
5. Capacity: 2 days to clear the accepted list through 12 mailboxes at 30 sends per mailbox per day (planning input, not a provider limit); 4 signals expire while queued.

## What the gate stopped, priced by kind of loss

First-failure gate only, so no row is counted twice. Off-ICP waste and mailing an opt-out are different kinds of loss and are priced differently on purpose.

| Gate | Rows blocked | Kind of loss | Low | Base | High |
|---|---:|---|---:|---:|---:|
| suppression | 314 | relationship and compliance risk | $7,850 | $23,550 | $62,800 |
| crm_status | 288 | relationship risk | $4,320 | $11,520 | $28,800 |
| verification | 282 | deliverability risk | $564 | $2,256 | $7,050 |
| cooldown | 266 | reputation risk | $798 | $2,660 | $7,980 |
| seniority | 194 | wasted capacity | $194 | $776 | $1,940 |
| icp_industry | 171 | wasted capacity | $171 | $513 | $1,368 |
| signal | 131 | wasted personalisation | $262 | $917 | $2,358 |
| opt_out | 121 | compliance risk | $3,025 | $9,075 | $24,200 |
| region | 36 | wasted capacity | $36 | $108 | $288 |
| account_cap | 33 | account fatigue | $33 | $165 | $495 |
| contactability | 27 | deliverability risk | $54 | $162 | $405 |
| icp_size | 19 | wasted capacity | $19 | $57 | $152 |
| dedupe | 13 | account fatigue | $13 | $52 | $156 |
| **Total modelled exposure avoided** | **1895** | | **$17,339** | **$51,811** | **$137,992** |

## Personalisation capacity

Tier 1 is 166 rows. At 240 research minutes per day, deep personalisation for all of tier 1 takes 8.3 days, and 146 tier 1 rows overflow one day of capacity and are downgraded to tier 2 copy depth in priority order, named in the plan output, not dropped. The decision this forces: add research capacity, raise the tier 1 bar, or accept shallower copy on the overflow. The gate makes the trade-off visible; it does not make it go away.

Research is the bottleneck, not sending: tier 1 personalisation needs 8.3 days at capacity while the mailbox queue below clears in 2 days. Under these assumptions the honest options are to raise the tier 1 bar (see tier1_priority_85 in the sensitivity table), staff more research time, or downgrade the overflow on purpose. Pretending all 166 rows get deep personalisation this week is how quality quietly dies.

## Mailbox queue and signal expiry

Accepted rows send in priority order at 360 per day and clear in 2 days. 4 accepted signals pass their hard expiry before their queue day. Those rows were sendable when gated and stale when sent, which is a capacity problem wearing a list-quality costume. Options: more mailboxes, a tighter tier 3, or re-gating the tail before it sends.

## Threshold sensitivity

One threshold moves at a time. Sendable contacts lost versus base are priced at the what-if value per sendable contact, so being too strict has a cost in the same table as bad sends.

| Variant | Accepted | Tier 1 | Accounts | Personalisation hours | Exposure avoided (base) | Sendable vs base | False-rejection cost (base) |
|---|---:|---:|---:|---:|---:|---:|---:|
| base | 505 | 166 | 391 | 54.3 | $51,811 | +0 | $0 |
| confidence_floor_0.40 | 515 | 166 | 396 | 55.0 | $51,736 | +10 | $0 |
| confidence_floor_0.60 | 470 | 164 | 372 | 51.9 | $52,064 | -35 | $210 |
| confidence_floor_0.70 | 411 | 153 | 331 | 46.7 | $52,509 | -94 | $564 |
| cooldown_30d | 560 | 191 | 423 | 61.2 | $50,726 | +55 | $0 |
| cooldown_180d | 401 | 123 | 329 | 42.0 | $53,741 | -104 | $624 |
| account_cap_1 | 391 | 147 | 391 | 44.3 | $52,383 | -114 | $684 |
| account_cap_3 | 531 | 168 | 391 | 56.2 | $51,680 | +26 | $0 |
| account_cap_5 | 537 | 169 | 391 | 56.8 | $51,650 | +32 | $0 |
| tier1_priority_65 | 505 | 299 | 391 | 72.1 | $51,811 | +0 | $0 |
| tier1_priority_85 | 505 | 25 | 391 | 35.5 | $51,811 | +0 | $0 |
| allow_catch_all | 533 | 178 | 411 | 57.7 | $51,431 | +28 | $0 |

Reading the table: loosening the confidence floor or allowing catch-all buys volume with modelled exposure. Tightening cooldown or the account cap protects accounts and costs sendable contacts. The base settings are preferred under these assumptions, not optimal in any absolute sense. Evidence that would change the choice: positive reply rate and meetings by tier and signal type, bounce and complaint rate by verification status, and reply rate by days since last sequence. Until that evidence exists, thresholds are judgement with the price tag showing.

## Defect recovery (code test, not accuracy)

The generator injected known defects and kept the labels in a file the gate never reads. Recovery below tests the code against its own rules. The same author wrote both, so this is not real-world accuracy and must not be quoted as such.

| Injected defect | Rows | Blocked | Blocked rate |
|---|---:|---:|---:|
| below_seniority_bar | 507 | 507 | 100% |
| cooldown | 370 | 370 | 100% |
| crm_blocked | 336 | 336 | 100% |
| duplicate_email | 277 | 251 | 91% |
| edge_bad_employee_count | 11 | 11 | 100% |
| edge_domain_mismatch | 11 | 11 | 100% |
| edge_future_signal | 11 | 11 | 100% |
| edge_missing_detail | 11 | 11 | 100% |
| edge_missing_domain | 10 | 10 | 100% |
| edge_missing_email | 11 | 11 | 100% |
| edge_role_inbox | 11 | 11 | 100% |
| edge_unknown_signal | 10 | 10 | 100% |
| low_confidence_signal | 71 | 71 | 100% |
| off_icp_industry | 348 | 348 | 100% |
| off_icp_size | 35 | 35 | 100% |
| opt_out | 112 | 112 | 100% |
| stale_signal | 304 | 304 | 100% |
| suppressed | 314 | 314 | 100% |
| unsupported_region | 86 | 86 | 100% |
| unverified_email | 484 | 484 | 100% |
| weak_intent | 125 | 125 | 100% |

Duplicate-email rows block below 100 percent by design: one copy of each duplicated contact is kept, the rest are deduped. Every hard block (suppressed, opt-out, CRM-blocked, unverified, stale) must read 100 percent or the gate has a leak.

Rows with no injected defect: 510, of which 479 accepted (94%). The rest were stopped by the account cap, dedupe or a threshold, which is the false-rejection side of the trade-off.

## Data

2400 synthetic signal rows across 1141 fictional accounts, 210 suppression rows, seed 20261217. Distributions are author-chosen and plausible, not sourced. Acceptance rate on this data is set by the generator's defect rates, not a market benchmark. See data/DATA_CARD.md.

## What this does not prove

Reply lift, deliverability gains, meetings or revenue. Those need live sends against a control, which this artefact deliberately does not do. What it demonstrates is the decision layer: who may be sequenced, in what order, with what copy depth, under what capacity, and what each threshold choice costs under stated assumptions.

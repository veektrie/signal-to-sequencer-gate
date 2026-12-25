# Signal to sequencer gate

The decision layer between a Clay signal table and a sequencer. Signal rows go in. A Smartlead and Instantly ready list comes out, ranked by priority, tiered by urgency, routed to different copy depth, and every row, accepted or rejected, carries an explainable reason with a full gate trace. Nothing reaches a sequencer unless it passes suppression, CRM status, opt-out, cooldown, contactability, verification, ICP fit, seniority and signal evidence.

> Synthetic data only: no real people, companies, emails or sends, and no client claim. Every dummy email uses the `.invalid` TLD so nothing here can be sent by accident. Costs, capacities and distributions are illustrative inputs chosen by the author. Outputs show how the decision logic behaves. They are not client results, benchmarks or forecasts.

## The short version

- **Problem:** signal lists fail expensively after send. Existing customers get cold sequences, opt-outs get mailed, pattern-guessed emails burn sending domains, stale triggers get personalised as news, and three contacts at one account get sequenced the same week. Each failure is cheap to catch before upload.
- **Decision this makes:** who may be sequenced, in what order, with what copy depth, under what research and mailbox capacity, and what each threshold choice costs.
- **Scale run:** 2,400 synthetic signal rows across 1,141 fictional accounts. 505 contacts at 391 accounts are sequencer-safe. 1,895 rows (79%) are blocked with a named gate and reason. Modelled exposure avoided is $17,339 to $137,992 (base $51,811) under the explicit assumptions in `assumptions.json`. A range, not savings. Full analysis in [results/commercial_report.md](results/commercial_report.md).
- **Run it in 60 seconds:** `python3 gate.py` for the readable 42-row fixture, `python3 commercial.py` for the scale run and commercial report, `python3 -m unittest discover` for the 60 tests. Python 3 standard library only.

## Commercial stakes

A sequencer will happily send to anyone you upload. The cost of a bad send depends on the kind of bad:

| Kind of bad send | What it actually costs |
|---|---|
| Existing customer, open opportunity, opt-out, competitor | Trust, complaint handling, compliance exposure, a confused champion mid-deal |
| Risky, catch-all or unverified email | Bounces at scale, which is how sending domains die |
| Re-sequenced inside cooldown, third contact at one account | Spam complaints and account fatigue |
| Stale or evidence-free signal personalised as news | Research minutes and credibility, spent on a trigger that is not live |
| Off-ICP industry, size, region or junior title | The sequence slot, the account's first impression, reply-rate dilution |

The commercial layer in `commercial.py` prices each blocked category separately at low, base and high assumptions, because off-ICP waste and mailing an opt-out are not the same kind of loss. It also prices the other side: sendable contacts lost when a threshold tightens, so being too strict has a cost in the same table as bad sends. Without that, any model always favours rejecting more.

Three findings from the scale run that a CEO would act on:

1. **Research is the bottleneck, not sending.** Tier 1 is 166 rows. At 240 research minutes a day, deep personalisation for all of tier 1 takes 8.3 days, while the mailbox queue clears the whole accepted list in 2 days. Under these assumptions the honest options are raising the tier 1 bar, staffing more research time, or downgrading the overflow on purpose. Pretending all 166 get deep personalisation this week is how quality quietly dies.
2. **Tiering saves real hours.** Planned personalisation by tier is 54.3 hours versus 101.0 hours if every accepted row got deep personalisation.
3. **Signals expire in the queue.** 4 accepted signals pass their hard expiry before their queue day. Sendable when gated, stale when sent. That is a capacity problem wearing a list-quality costume, and the fix is capacity, a tighter tier 3, or re-gating the tail before it sends.

Threshold sensitivity (one threshold at a time, full table in [results/threshold_sensitivity.csv](results/threshold_sensitivity.csv)): allowing catch-all buys 28 contacts and $380 of base modelled exposure. A 180-day cooldown protects accounts and costs 104 sendable contacts, priced at $624 of what-if value. Raising the tier 1 bar from 75 to 85 cuts tier 1 from 166 to 25 rows and personalisation from 54.3 to 35.5 hours. The base settings are preferred under these assumptions, not optimal in any absolute sense. Evidence that would change the choice: positive reply rate and meetings by tier and signal type, bounce and complaint rate by verification status, reply rate by days since last sequence.

## Architecture

```mermaid
flowchart LR
    A[Clay signal table export] --> B[Schema validation]
    S[Suppression list, scoped and dated] --> C[Gate: eligibility, shadow evaluation]
    B --> C
    R[CRM status, opt-outs, sequence history] --> C
    C --> D[Scoring: fit plus decayed signal]
    D --> E[Rank, dedupe by priority, account cap]
    E --> F[Tier routing by copy depth]
    F --> G[sequencer_ready.csv for Smartlead or Instantly]
    C --> H[rejected.csv with reasons and all failed gates]
    E --> I[audit_log.csv, every row]
    E --> J[run_summary.json with data-quality report]
    G --> K[Commercial layer: exposure, capacity, queue, sensitivity]
```

| Module | Job |
|---|---|
| `signals.py` | Signal taxonomy: base strength, half-life, hard expiry, why-now framing, hook template, decay and corroboration scoring |
| `gate.py` | Schema validation, eligibility gates in fixed order with shadow evaluation, cross-row blocks, ICP fit, tiering and routing, priority dedupe, account cap, audit log, data-quality report, CLI |
| `generate_dataset.py` | Deterministic synthetic dataset at operating scale, with defect truth labels the gate never reads |
| `commercial.py` | Modelled exposure by kind of loss, personalisation capacity allocation, mailbox queue with signal expiry, threshold sensitivity, defect recovery, commercial report |
| `assumptions.json` | Every cost and capacity input, low/base/high with rationale, labelled illustrative |

## Data

Two datasets, both synthetic and labelled in every output file, because screenshots lose README context:

- **Golden fixture:** 42 hand-built rows in `dummy_signals.csv` covering all seven signal types and the edge cases, 4 scoped suppressions including one expired. Small enough to read row by row. Run date fixed at 2026-12-17 so output is reproducible.
- **Scale dataset:** 2,400 generated rows across 1,141 fictional accounts, 210 suppression rows, seed 20261217, byte-identical on regeneration. Distributions, defect injection and honest limits in [data/DATA_CARD.md](data/DATA_CARD.md). Defect truth labels live in `data/synthetic_truth.csv`, which the gate never reads, so recovery can be measured: every hard block (suppressed, opt-out, CRM-blocked, unverified, stale) blocks at 100% on injected defects, and 94% of rows with no injected defect are accepted. That tests the code against its own rules. The same author wrote both, so it is not real-world accuracy.

## Signal taxonomy

A funding round from nine days ago, a new VP Sales, a hiring spike and a third-party intent surge are different reasons to talk, with different shelf lives. Intent decays in weeks. Leadership change holds for a quarter. A gate that cannot tell them apart spends deep personalisation on stale triggers and segment copy on live ones.

| Signal | Base points | Half-life | Hard expiry | Why now |
|--------|-------------|-----------|-------------|---------|
| funding | 40 | 45 days | 90 days | New capital means new headcount targets and budget to hit them |
| leadership_change | 38 | 60 days | 90 days | A new revenue leader rebuilds the stack and playbook in the first quarter |
| intent_surge | 36 | 14 days | 30 days | Third-party intent is a this-week signal, not a this-quarter one |
| hiring_sales | 34 | 30 days | 60 days | Hiring sellers before pipeline exists strands quota capacity |
| expansion | 26 | 60 days | 90 days | A new market needs a new account list, not a copy of the old one |
| product_launch | 24 | 30 days | 60 days | A launch creates a new buyer the account list must match |
| tech_change | 22 | 45 days | 90 days | A stack change opens a window while workflows are rewired anyway |

Signal score is base points times decay times confidence, where decay halves at the half-life. Confidence below 0.5 is rejected outright, because personalising on a rumour is worse than not personalising. Intent surges also need an intent score of 70 or more. Every signal needs an evidence detail, the specific fact the hook cites, or the row is rejected. A hook that could apply to any company is not personalisation. Secondary signals corroborate the primary trigger for a bonus capped at 8 points. A copy of the primary signal is not corroboration, a secondary below the confidence floor is a rumour, and corroboration never rescues an expired primary.

## Gates, in order

Order is the judgement. Suppression runs before signal strength so a strong trigger can never outrank an opt-out. Verification runs before fit so a perfect-fit account with a risky email still stops. Ranking runs before dedupe and the account cap so the strongest row wins, not whichever row the export listed first.

Every gate runs on every row (shadow evaluation). The decision reason is the first failure, which is the reason a human reads. All failures are recorded, so rejection counts do not depend on gate order and the cost model does not misattribute exposure. On the scale run, 941 of 1,895 blocked rows fail more than one gate.

| # | Gate | Rule | Failure it catches |
|---|------|------|--------------------|
| 0 | Schema | Required columns present or the run stops, duplicate row IDs quarantined | A broken export silently producing a partial list |
| 1 | Suppression | Scoped by email, domain or company, dated, checked against the email, company domain, email domain and parent domains. Opt-outs never expire | Existing customers, opt-outs, competitors. A blank domain field or a mail subdomain cannot bypass it. Expired non-opt-out suppressions stop blocking, so a lapsed open opportunity re-enters honestly |
| 2 | CRM status | Customers, open opportunities and recent churn blocked, including via sibling rows at the account. Unknown statuses fail closed | Cold outbound landing on accounts already in conversation |
| 3 | Opt-out and cooldown | Opt-outs blocked across duplicate rows, 90-day re-sequence cooldown, unknown values fail closed | Burning a contact who opted out, or who heard from you three weeks ago |
| 4 | Contactability | Email present, well formed, a person not a role inbox, domain present and matching | Role inboxes, pattern guesses, wrong-company enrichment |
| 5 | Verification | Only verified status passes. Catch-all stops too, unless `--allow-catch-all` is set as an explicit risk decision | Risky emails burning sending domains |
| 6 | ICP industry | SaaS, fintech and payments in this dummy spec | Off-ICP verticals diluting reply rates |
| 7 | ICP size | 20 to 2,000 employees, ranges parsed, bad counts fail closed | Micro companies with no budget, enterprise accounts needing a different motion |
| 8 | Region | Only regions with a supported motion | Sequencing where there is no compliant or staffed motion |
| 9 | Seniority | Title taxonomy with word boundaries and wrong-function exclusions | Copy written for a VP landing on a junior rep, an SDR manager, an HR Director or an assistant to the VP |
| 10 | Signal evidence | Known type, evidence detail, valid date, confidence floor, per-type expiry | Stale, future-dated, unknown or rumour-grade triggers written up as news |
| 11 | Dedupe | Highest-priority row per email wins, ties break deterministically | Same person sequenced twice under different signals |
| 12 | Account cap | Maximum 2 accepted contacts per account per run | Three same-run sequences reading as spam inside one account |

Blocks carry across rows. If any row for a contact says opt-out, or any row for an account says customer, every row for that contact or account is blocked, and the reason cites the source row. Exports disagree with themselves. The safest row wins. On the scale run there are 137 duplicate contacts and 37 with conflicting opt-out or CRM values.

## Scoring, tiering and routing

Priority score is fit plus signal, 0 to 100. Fit is 0 to 55: industry, size band with a core 50 to 500 sweet spot, region, seniority. Signal is 0 to 45 after decay, confidence and the capped corroboration bonus. Fit is eligibility and quality. Signal is urgency. Keeping them separate in the output is what makes the score explainable instead of a single opaque number.

Tier 1 needs priority 75 or more and a live signal score of 18 or more, because fit alone is not urgency. Tier 2 needs priority 55 or more and a signal score of 8 or more, because maximum fit alone would otherwise reach tier 2 with almost no reason to talk now. Tier 3 is the rest. Tiers route to different motions, not just different labels:

| Tier | Route | Copy depth | Channel plan |
|------|-------|------------|--------------|
| tier_1 | signal_tier1_multichannel | Deep personalisation | Email plus LinkedIn touch, manual review before send |
| tier_2 | signal_tier2_email | Signal hook plus segment proof | Email sequence, hook checked against signal detail |
| tier_3 | signal_tier3_nurture | Segment copy only | Email nurture, no deep personalisation spend, no personalised hook exported |

Every accepted row carries `row_id`, `run_id`, `score_breakdown`, `why_now` and, for tiers 1 and 2, `custom_first_line_hook` as sequencer custom variables, so a rep or reviewer can see exactly why this person, why now, and what the first line claims, and replies can be joined back to the decision that produced them.

## Worked example (golden fixture)

Input: 42 dummy rows, 4 scoped suppressions including one expired, run date 2026-12-17.

```text
Rows in: 42  Accepted: 13  Rejected: 29
Expired suppressions ignored: returnco.invalid

Accepted, priority order (excerpt, full list in sequencer_ready.csv):
- jonas@samplepay.invalid  SamplePay Demo  tier_1  priority 94.9 (fit 55 + signal 39.9)  funding
- xan@corroborate.invalid  Corroborate Demo  tier_1  priority 88.7 (fit 55 + signal 33.7)  funding
- maya@exampleco.invalid  ExampleCo Demo  tier_1  priority 88.2 (fit 53 + signal 35.2)  funding
- abby@returnco.invalid  ReturnCo Demo  tier_1  priority 87.3 (fit 55 + signal 32.3)  leadership_change
- tara@intentco.invalid  IntentCo Demo  tier_1  priority 81.4 (fit 55 + signal 26.4)  intent_surge
- vera@stackco.invalid  StackCo Demo  tier_2  priority 71.5 (fit 53 + signal 18.5)  tech_change
- rae@slowco.invalid  SlowCo Demo  tier_3  priority 44.5 (fit 40 + signal 4.5)  tech_change
```

Three decisions worth reading in the full output:

1. Maya at ExampleCo appears twice, once on a hiring signal and once on funding. The funding row wins dedupe on priority, 88.2 over 79, even though it was exported second. First-row-wins would have sequenced the weaker reason to talk.
2. SamplePay has three eligible contacts. Jonas and Yara are accepted, Zed is rejected by the account cap. The account gets at most two contacts in this run, not a pile-on. Coordinating the motion across runs is a production concern, named under limits.
3. ReturnCo was suppressed for an open opportunity that expired on 2026-11-30. The suppression stops blocking, the new leadership signal is live, and the row is accepted tier 1. Suppression with no expiry quietly shrinks the market forever. Opt-outs are the exception: they never expire, even if the data says they do.

One accepted row, explainability included:

```text
jonas@samplepay.invalid, tier_1, priority 94.9
score_breakdown: fit 55 = industry 25 + size 15 (core 50-500 band, 340 employees)
  + region 5 (amer) + seniority 10; signal 39.9 = funding base 40 x decay 0.87
  (9d old, half-life 45d) x confidence 0.95 = 33.1 + secondary bonus 6.8
  (hiring_sales +6.8); priority 94.9
hook: Saw the Series B announcement for the payments platform. Teams at that
  stage usually feel pipeline pressure first.
why_now: New capital usually means new headcount targets and budget to hit them.
```

Rejected rows each carry the first-failure reason plus every failed gate, for example `signal stale: intent_surge is 46 days old, limit is 30`, `sequenced 21 days ago, cooldown is 90`, and `signal confidence too low to personalise on: 0.35 (floor 0.5)`. `audit_log.csv` records every row with its gate trace, such as `suppression:pass>crm_status:pass>opt_out:pass>cooldown:pass>contactability:pass>verification:fail`. `run_summary.json` reports acceptance rate, tier mix, signal mix, campaign routes, rejections by first-failure gate, shadow failures by gate, the full config, and a data-quality report covering missingness, duplicates, conflicting records and defaulted confidence. The run ID hashes the inputs, the full config and the code version, so two runs that can produce different output never share an ID. Full fixture run in `run-log.txt`.

## Trade-offs, stated plainly

- **Catch-all blocked by default.** It costs volume (28 contacts on the scale run) and protects the domain. The flag exists so loosening it is a named risk decision with a price, not a quiet edit.
- **Account cap of two per run.** It protects the account's first impression and costs sendable contacts (cap of one loses 114, cap of three gains 26). The cap is per run, not per week. Cross-run coordination needs sequence history from the CRM.
- **Fail closed everywhere.** Unknown CRM status, unknown opt-out value, missing domain, bad dates and bad counts all reject. This trades a small number of false rejections for never mailing on a data error. The sensitivity table prices that trade.
- **Confidence floor of 0.5.** Personalising on a rumour is worse than segment copy. Raising the floor to 0.7 costs 94 sendable contacts on the scale run for about $700 of base modelled exposure. Under these assumptions that trade is not worth it without reply-rate evidence by confidence band.
- **Tier 1 bar at 75.** At the scale run's volume it produces more tier 1 rows than research capacity can serve. That is a staffing or threshold decision the report surfaces, not a defect the gate hides.

## Ownership and operating view

- A human reviews tier 1 before send. The gate ranks and explains; it does not approve its own deepest personalisation.
- Threshold changes go through the sensitivity table first, with the false-rejection cost showing, and the config is stamped into every run summary and run ID.
- When the reject rate spikes, read the data-quality report before touching thresholds. A spike in one gate with rising missingness or conflicts is an export problem. A spike in stale signals is a sourcing problem. A spike in suppression hits is a list-building problem.
- Suppression, CRM status and sequence history are owned by the CRM in production. This gate consumes them; it must never become a second, drifting copy of them.

## Run it

```bash
python3 gate.py                  # 42-row fixture: sequencer_ready.csv, rejected.csv,
                                 # audit_log.csv, run_summary.json
python3 generate_dataset.py      # regenerate the 2,400-row synthetic dataset (seeded)
python3 commercial.py            # scale run: results/commercial_report.md,
                                 # scale_run_summary.json, threshold_sensitivity.csv
python3 gate.py --input data/synthetic_signals.csv \
  --suppression data/synthetic_suppression.csv --out-dir /tmp/scale
python3 gate.py --run-date 2027-01-15 --max-per-domain 3 --cooldown-days 60
python3 gate.py --allow-catch-all   # explicit risk decision, off by default
python3 -m unittest discover -v  # 60 tests
```

Python 3 standard library only, no dependencies. Outputs are committed so the worked example and the commercial report can be read without running anything. CI runs the tests on Python 3.11 and 3.12 and checks dataset determinism.

Tests cover the gates end to end, plus the failure modes a reviewer should probe: blank-domain and subdomain suppression bypass, opt-out, CRM and cooldown blocks leaking across duplicate rows, enums failing open, unknown suppression scopes, opt-out suppression expiring, title substring traps, fake corroboration, shadow evaluation, input-order invariance, every row getting exactly one decision, adding suppression never increasing acceptances, schema quarantine, config validation, spreadsheet formula injection, dataset determinism, and the commercial model's capacity and expiry arithmetic.

## What this demonstrates

Signal-based outbound judgement as code: a signal taxonomy with decay and expiry instead of one freshness rule for everything, suppression scoped and dated instead of a flat blocklist, blocks that carry across duplicate rows, fit separated from urgency, tiering that routes to different motions and copy depth, dedupe and account caps decided by priority, an audit trail that answers why any person was or was not sequenced, and a commercial layer that prices bad sends, false rejections, research capacity and mailbox capacity under stated assumptions. This is the layer between Clay enrichment and Smartlead or Instantly upload in a signal-based outbound engine, with HubSpot as the system of record for CRM status, suppression and sequence history.

## What this does not prove

Reply lift, deliverability gains, meetings or revenue. Those need live sends against a control, which this artefact deliberately does not do. Acceptance rates and defect recovery on synthetic data test the logic, not the market. Modelled exposure is a range under illustrative assumptions, not savings.

## Limits, and what production would need

- Suppression, CRM status and sequence history arrive as fields. Production pulls them from HubSpot at run time, including contact-level opt-outs, open opportunities, recent sequence history and account ownership, and writes the audit log back to the CRM. The account cap then coordinates across runs, not just within one.
- Email status arrives as a field. Production runs a verification provider in the enrichment waterfall and stores status, provider and date per contact, with catch-all handling decided per mailbox pool risk.
- Signal confidence is supplied by the source. Production calibrates confidence per provider against outcomes, because a funding database and a job-board scrape do not deserve the same trust.
- Scoring weights, half-lives and thresholds are illustrative. Production weights get tuned against positive reply rate and meetings booked per tier and per signal type, and re-tuned when a tier stops separating. A signal type that stops predicting replies loses points or gets retired.
- Title seniority is a taxonomy, not a model. Production normalises titles against a maintained mapping with a manual review queue for ambiguous titles.
- Cost and capacity assumptions are planning inputs. Production replaces them with measured bounce, complaint, reply and meeting rates, and the sensitivity table becomes a calibration loop instead of a what-if.
- Production version: run as a Clay webhook or scheduled job, write accepted rows to the sequencer by API with campaign routing per tier, respect mailbox daily caps and domain warm-up state, re-gate queued rows before they send, log every decision with row ID and reason, and alert when reject rate, suppression hits or stale-signal share spike.

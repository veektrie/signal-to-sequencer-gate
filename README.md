# Signal to sequencer gate

The gate between a Clay signal table and a sequencer. Dummy signal rows go in, a Smartlead and Instantly ready CSV comes out, and every row, accepted or rejected, carries an explainable reason with a full gate trace. Nothing reaches a sequencer unless it passes suppression, CRM status, cooldown, contactability, verification, ICP fit, seniority and signal evidence.

Dummy data only: no real people, companies, emails or sends, and no client claim. Every dummy email uses the .invalid TLD so nothing here can be sent by accident. Built as a labelled artefact to show signal-based outbound list logic end to end.

## The problem

Signal lists fail in predictable ways. An existing customer gets a cold sequence because the signal was strong. An opt-out gets mailed because suppression lived in a different tool. A pattern-guessed email burns a sending domain. A six-person company and a 5,200-person enterprise land in the same campaign with the same copy. A four-month-old hiring signal gets written up as news. Three contacts at one account get sequenced the same week and the account reads it as spam. Each failure is cheap to catch before upload and expensive after send, in deliverability, reputation and replies that start with an apology.

The subtler failure is treating every signal as equal. A funding round from nine days ago, a new VP Sales, a hiring spike and a website intent surge are different reasons to talk, with different shelf lives. Intent decays in weeks. Leadership change holds for a quarter. A gate that cannot tell them apart will spend deep personalisation on stale triggers and segment copy on live ones.

## Architecture

```mermaid
flowchart LR
    A[Clay signal table export] --> B[Gate: eligibility]
    S[Suppression list, scoped and dated] --> B
    C[CRM status and sequence history] --> B
    B --> D[Scoring: fit plus decayed signal]
    D --> E[Rank, dedupe by priority, account cap]
    E --> F[Tier routing]
    F --> G[sequencer_ready.csv for Smartlead or Instantly]
    B --> H[rejected.csv with reasons]
    E --> I[audit_log.csv, every row]
    E --> J[run_summary.json]
```

Two modules, standard library only:

- `signals.py`: the signal taxonomy. Each signal type has a base strength, a half-life, a hard expiry, a why-now framing and a hook template. Scoring decays exponentially with age and scales with source confidence. Secondary signals corroborate the primary trigger for a capped bonus.
- `gate.py`: eligibility gates in fixed order, ICP fit scoring, tiering and campaign routing, priority-ranked dedupe, per-account contact cap, audit log and run summary. CLI flags for input, suppression, output directory, run date and account cap.

## Signal taxonomy

| Signal | Base points | Half-life | Hard expiry | Why now |
|--------|-------------|-----------|-------------|---------|
| funding | 40 | 45 days | 90 days | New capital means new headcount targets and budget to hit them |
| leadership_change | 38 | 60 days | 90 days | A new revenue leader rebuilds the stack and playbook in the first quarter |
| intent_surge | 36 | 14 days | 30 days | Third-party intent is a this-week signal, not a this-quarter one |
| hiring_sales | 34 | 30 days | 60 days | Hiring sellers before pipeline exists strands quota capacity |
| expansion | 26 | 60 days | 90 days | A new market needs a new account list, not a copy of the old one |
| product_launch | 24 | 30 days | 60 days | A launch creates a new buyer the account list must match |
| tech_change | 22 | 45 days | 90 days | A stack change opens a window while workflows are rewired anyway |

Signal score is base points times decay times confidence, where decay halves at the half-life: a hiring signal scores full value today, half at 30 days, a quarter at 60, then expires. Confidence below 0.5 is rejected outright, because personalising on a rumour is worse than not personalising. Intent surges also need an intent score of 70 or more. Every signal needs an evidence detail, the specific fact the hook cites, or the row is rejected. A hook that could apply to any company is not personalisation.

Secondary signals, in `type:date:confidence` form, add a corroboration bonus capped at 8 points. Funding plus hiring plus a new leader is a stronger reason to talk than funding alone, but corroboration never rescues an expired primary signal, and expired secondary signals add nothing.

## Gates, in order

Order is the judgement. Suppression runs before signal strength so a strong trigger can never outrank an opt-out. Verification runs before fit so a perfect-fit account with a risky email still stops. Ranking runs before dedupe and the account cap so the strongest row wins, not whichever row the export listed first.

| # | Gate | Rule | Failure it catches |
|---|------|------|--------------------|
| 1 | Suppression | Scoped by email, domain or company, with expiry dates | Existing customers, opt-outs, competitors. Expired suppressions stop blocking, so a lapsed open opportunity re-enters honestly |
| 2 | CRM status | Customers, open opportunities and recent churn are blocked | Cold outbound landing on accounts already in conversation |
| 3 | Opt-out and cooldown | Opted-out contacts blocked, 90-day re-sequence cooldown | Burning a contact who heard from you three weeks ago |
| 4 | Contactability | Email present, well formed, a person not a role inbox, domain matches company | info@ inboxes, pattern guesses, wrong-company enrichment |
| 5 | Verification | Only verified status passes, catch-all stops too | Risky emails burning sending domains |
| 6 | ICP industry | SaaS, fintech and payments in this dummy spec | Off-ICP verticals diluting reply rates |
| 7 | ICP size | 20 to 2,000 employees, ranges parsed, bad counts fail closed | Micro companies with no budget, enterprise accounts needing a different motion |
| 8 | Region | Only regions with a supported motion | Sequencing where there is no compliant or staffed motion |
| 9 | Seniority | Title taxonomy with abbreviations, manager and rep titles excluded | Copy written for a VP landing on a junior rep or an SDR manager |
| 10 | Signal evidence | Known type, evidence detail, valid date, confidence floor, per-type expiry | Stale, future-dated, unknown or rumour-grade triggers written up as news |
| 11 | Dedupe | Highest-priority row per email wins | Same person sequenced twice under different signals |
| 12 | Account cap | Maximum 2 accepted contacts per domain | Three same-week sequences reading as spam at one account |

## Scoring, tiering and routing

Priority score is fit plus signal, 0 to 100. Fit is 0 to 55: industry, size band with a core 50 to 500 sweet spot, region, seniority. Signal is 0 to 45 after decay, confidence and the capped corroboration bonus. Fit is eligibility and quality. Signal is urgency. Keeping them separate in the output is what makes the score explainable instead of a single opaque number.

Tier 1 needs priority 75 or more and a live signal score of 18 or more, because fit alone is not urgency. Tier 2 is priority 55 or more. Tier 3 is the rest. Tiers route to different motions, not just different labels:

| Tier | Route | Copy depth | Channel plan |
|------|-------|------------|--------------|
| tier_1 | signal_tier1_multichannel | Deep personalisation | Email plus LinkedIn touch, manual review before send |
| tier_2 | signal_tier2_email | Signal hook plus segment proof | Email sequence, hook checked against signal detail |
| tier_3 | signal_tier3_nurture | Segment copy only | Email nurture, no deep personalisation spend |

Every accepted row carries `score_breakdown`, `why_now` and `custom_first_line_hook` as sequencer custom variables, so a rep or a reviewer can see exactly why this person, why now, and what the first line claims.

## Worked example

Input: 42 dummy rows in `dummy_signals.csv` covering all seven signal types and the edge cases, 4 scoped suppressions in `dummy_suppression.csv` including one expired, run date fixed at 2026-12-17 so output is reproducible.

```text
Rows in: 42  Accepted: 13  Rejected: 29
Expired suppressions ignored: returnco.invalid

Accepted, priority order (sequencer_ready.csv):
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
2. SamplePay has three eligible contacts. Jonas and Yara are accepted, Zed is rejected by the account cap. The account gets a coordinated motion, not a pile-on.
3. ReturnCo was suppressed for an open opportunity that expired on 2026-11-30. The suppression stops blocking, the new leadership signal is live, and the row is accepted tier 1. Suppression with no expiry quietly shrinks the market forever.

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

Rejected rows each carry the gate and the reason, for example `signal stale: intent_surge is 46 days old, limit is 30`, `sequenced 21 days ago, cooldown is 90`, and `signal confidence too low to personalise on: 0.35`. `audit_log.csv` records every row with its gate trace, such as `suppression:pass>crm_status:pass>cooldown:pass>contactability:pass>verification:fail`, plus scores and reason. `run_summary.json` reports acceptance rate, tier mix, accepted signal mix, campaign routes and rejections by gate, which is the list-quality dashboard in miniature. Full run in `run-log.txt`.

## Run it

```bash
python3 gate.py                 # writes sequencer_ready.csv, rejected.csv,
                                # audit_log.csv and run_summary.json
python3 gate.py --run-date 2027-01-15 --max-per-domain 3
python3 -m unittest discover -v # 30 tests
```

Python 3 standard library only. Sample data: `dummy_signals.csv`, `dummy_suppression.csv`. Outputs are committed so the worked example can be read without running anything.

## What this proves

Signal-based outbound judgement as code: a signal taxonomy with decay and expiry instead of one freshness rule for everything, suppression scoped and dated instead of a flat blocklist, fit separated from urgency, tiering that routes to different motions and copy depth, dedupe and account caps decided by priority, and an audit trail that answers why any person was or was not sequenced. This is the layer between Clay enrichment and Smartlead or Instantly upload in a signal-based outbound engine, with HubSpot as the system of record for CRM status, suppression and sequence history.

## Limits, and what production would need

- Suppression, CRM status and sequence history arrive as fields. Production pulls them from HubSpot at run time, including contact-level opt-outs, open opportunities, recent sequence history and account ownership, and writes the audit log back to the CRM.
- Email status arrives as a field. Production runs a verification provider in the enrichment waterfall and stores status, provider and date per contact, with catch-all handling decided per mailbox pool risk.
- Signal confidence is supplied by the source. Production calibrates confidence per provider against outcomes, because a funding database and a job-board scrape do not deserve the same trust.
- Scoring weights and half-lives are illustrative. Production weights get tuned against positive reply rate and meetings booked per tier and per signal type, and re-tuned when a tier stops separating. A signal type that stops predicting replies loses points or gets retired.
- Title seniority is a taxonomy, not a model. Production normalises titles against a maintained mapping with a manual review queue for ambiguous titles.
- Production version: run as a Clay webhook or scheduled job, write accepted rows to the sequencer by API with campaign routing per tier, respect mailbox daily caps and domain warm-up state, log every decision with row id and reason, and alert when reject rate, suppression hits or stale-signal share spike.

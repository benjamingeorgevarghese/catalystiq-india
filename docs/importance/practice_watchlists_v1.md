# Practice watchlists (watchlists-v1, fixed 2026-12-20)

Fixed lists for judging AI runs on the 100 practice filings (sample-v1, guide-v1, rules-v1). Every run is reported against these same filings and denominators; change them only as a new version, before a run, never after seeing its results.

**Caveat:** Claude's reading of guide-v1, not verified labels. Drawn up after seeing the 4B and 8B answers on these practice filings, so they are a tuning aid for practice, not an unbiased test. Test filings are not listed and were not looked at.

Generated from `practice_watchlists_v1.json` (the copy scripts read). Earlier reports said "6 hidden-news filings" and then "4": the 6 included the two press releases (#21, #167), which rules-v1 already rates Medium, so the keyword rules do not miss them. They are now their own list, and the keyword-missed list is 4.

## News in the text that the keyword rules miss (4)

rules-v1 says Low because NSE's subject gives no clue, but NSE's short text states an event that guide-v1 puts at High or Medium. This is the AI's own job: the one thing subject keywords cannot do.

Counts as right: High or Medium.

| # | Company | NSE subject | rules-v1 | Why it is on the list |
|---|---|---|---|---|
| 121 | Karur Vysya Bank Limited | Updates | low | disbursement of a tranche of a USD 125 million borrowing (fund raising) |
| 160 | Samvardhana Motherson International Limited | General Updates | low | acquisition of Akebono Brake Industry, Japan (acquisition) |
| 184 | Agastya Energy and Infrastructure Limited | General Updates | low | withdrawal and cancellation of a proposed preferential issue (fund raising) |
| 215 | Orchid Pharma Limited | Updates | low | licensing and supply agreement with Arcera Life Sciences (contract) |

## Borderline: something in the text, but either answer is defensible (3)

Reported for information only, never scored.

Counts as right: not scored.

| # | Company | NSE subject | rules-v1 | Why it is on the list |
|---|---|---|---|---|
| 122 | JSW Steel Limited | Record Date | low | record date for an amalgamation (guide: record dates Low; the merger itself High) |
| 187 | Nexus Select Trust | Disclosure of Valuation report | low | valuation report for an acquisition (a supporting report, not the deal) |
| 264 | Star Cement Limited | Granting/withdrawal/surrender/cancellation/suspension of key licenses/ regulatory approvals | low | environmental clearance for a material subsidiary (an approval; the guide does not list it) |

## The subject names the event, but rules-v1 has no keyword for it (10)

rules-v1 says Low although NSE's subject itself names a High or Medium event under guide-v1. Better keywords would catch these, so they show the rules' gaps, not something only an AI can do.

Counts as right: High or Medium.

| # | Company | NSE subject | rules-v1 | Why it is on the list |
|---|---|---|---|---|
| 44 | Fiem Industries Limited | Strikes/Lockouts/Disturbances | low | strikes or lockouts |
| 96 | Orchid Pharma Limited | Preferential issue | low | preferential issue (fund raising) |
| 103 | Asian Granito India Limited | Diversification/Disinvestment | low | disinvestment by a subsidiary |
| 111 | Waterways Leisure Tourism Limited | Change in Management | low | change in management |
| 115 | Shakti Pumps (India) Limited | Commencement or postponement (Sub-para 1-Para B) | low | commencement or postponement of operations |
| 127 | Behari Lal Engineering Limited | Capacity addition (Sub-para 3-Para B) | low | capacity addition |
| 161 | Insolation Energy Limited | Issue of Securities | low | issue of securities, fund raising |
| 211 | E2E Networks Limited | Product launch | low | product launch |
| 258 | Pitti Engineering Limited | Change in Management | low | change of CFO (guide: High) |
| 288 | LEAP India Limited | Update-Slump Sale-XBRL | low | slump sale (sale of a business) |

## Clear news that the rules already rate Medium (2)

NSE's subject is 'Press Release', which rules-v1 rates Medium, so the keyword rules do not miss these. The AI should read them, not answer Can't tell.

Counts as right: High or Medium.

| # | Company | NSE subject | rules-v1 | Why it is on the list |
|---|---|---|---|---|
| 21 | One Mobikwik Systems Limited | Press Release | medium | partnership between MobiKwik and HDB Financial Services |
| 167 | Alembic Pharmaceuticals Limited | Press Release | medium | USFDA final approval for a drug |

## The subject names a High event, but the text gives no detail (11)

Orders, allotments, a buyback, acquisitions, regulator action. High or Medium counts; Can't tell is counted separately as over-cautious; Low is a miss.

Counts as right: High or Medium.

| # | Company | NSE subject | rules-v1 | Why it is on the list |
|---|---|---|---|---|
| 8 | Thirumalai Chemicals Limited | Action(s) taken or orders passed | high | action taken or orders passed |
| 79 | Sical Logistics Limited | Bagging/Receiving of orders/contracts  (Sub-para 4-Para B) | high | orders received |
| 81 | Dabur India Limited | Acquisition of 'to be incorporated companies'-XBRL | high | acquisition |
| 142 | Dilip Buildcon Limited | Bagging/Receiving of orders/contracts  (Sub-para 4-Para B) | high | orders received |
| 148 | SMC Global Securities Limited | Alteration Of Capital and Fund Raising-XBRL | high | allotment of securities |
| 170 | Modi Naturals Limited | Awarding of order(s)/contract(s)-(Sub-para 4-Para B) | high | orders awarded |
| 194 | Power & Instrumentation (Gujarat) Limited | Bagging/Receiving of orders/contracts  (Sub-para 4-Para B) | high | orders received |
| 202 | Larsen & Toubro Limited | Arrangements (Sub-para 2-Para B) | high | arrangements (tie-ups) |
| 245 | Patanjali Foods Limited | Buyback | high | buyback |
| 277 | MPS Limited | Update-Acquisition of 'to be incorporated companies'-XBRL | high | update on an acquisition |
| 280 | Marinetrans India Limited | Alteration Of Capital and Fund Raising-XBRL | high | allotment of securities |

## Routine notices that should stay Low (false alarms) (30)

guide-v1's Low list: analyst-meet schedules, trading-window notices, newspaper copies, certificates, meeting notices, record dates, interest or redemption payments, insider-trading forms. High or Medium here is a false alarm.

Counts as right: Low.

| # | Company | NSE subject | rules-v1 | Why it is on the list |
|---|---|---|---|---|
| 9 | Nupur Recyclers Limited | Analysts/Institutional Investor Meet/Con. Call Updates | low | analyst-meet schedule |
| 11 | Andhra Pradesh State Beverages Corporation Limited | NOC/No dues certificate/consent/permission | low | certificate |
| 20 | Embassy Office Parks REIT | Updates | low | insider-trading matter |
| 43 | Vishal Mega Mart Limited | Analysts/Institutional Investor Meet/Con. Call Updates | low | analyst-meet schedule |
| 45 | Bandhan Bank Limited | Trading Plan under PIT | low | insider-trading matter |
| 47 | Shivalik Bimetal Controls Limited | Revised Record date | low | record date |
| 50 | ECL Finance Limited | Record Date Updates | low | record date |
| 69 | Indegene Limited | Analysts/Institutional Investor Meet/Con. Call Updates | low | analyst-meet schedule |
| 86 | Five-Star Business Finance Limited | Analyst/Investor Meet Para A-XBRL | low | analyst-meet schedule |
| 108 | Sathlokhar Synergys E&C Global Limited | Analysts/Institutional Investor Meet/Con. Call Updates | low | analyst-meet schedule |
| 110 | Vedant Fashions Limited | Analysts/Institutional Investor Meet/Con. Call Updates | low | analyst-meet schedule |
| 131 | Power Grid Corporation of India Limited | Security Cover Certificate | low | certificate |
| 132 | Pranav Constructions Limited | Updates | low | insider-trading matter |
| 134 | IIFL Samasta Finance Limited | Confirmation of Redemption/Payment of Interest and Principal | low | interest or redemption payment |
| 152 | Power Finance Corporation Limited | Record Date Updates | low | record date |
| 156 | Mindspace Business Parks REIT | Prior Intimation to stock exchange | low | meeting notice |
| 159 | GPT Healthcare Limited | Trading Window-XBRL | low | trading window |
| 163 | Steamhouse India Limited | Trading Window | low | trading window |
| 173 | HEC Infra Projects Limited | Trading Window | low | trading window |
| 175 | GP Petroleums Limited | Shareholders meeting | low | meeting notice |
| 196 | Bank of Baroda | Notice Of Shareholders Meetings-XBRL | low | meeting notice |
| 217 | Solar Energy Corporation Of India Limited | Trading Window | low | trading window |
| 223 | Simplex Infrastructures Limited | Copy of Newspaper Publication | low | newspaper copy |
| 226 | Godavari Biorefineries Limited | Copy of Newspaper Publication | low | newspaper copy |
| 228 | CEAT Limited | Issue of Duplicate Share Certificate | low | certificate |
| 232 | NTPC Limited | Confirmation of Redemption/Payment of Interest and Principal | low | interest or redemption payment |
| 236 | Sathlokhar Synergys E&C Global Limited | Analyst/Investor Meet Para A-XBRL | low | analyst-meet schedule |
| 261 | Sejal Glass Limited | Analysts/Institutional Investor Meet/Con. Call Updates | low | analyst-meet schedule |
| 278 | Power Grid Corporation of India Limited | Security Cover Certificate | low | certificate |
| 287 | Ravita Engineering Services Limited | Shareholders meeting | low | meeting notice |

## Same wording, same answer (12 groups)

Each group's filings say the same thing in the same words; a consistent model gives every filing in a group the same level.

- allotment of securities: #148, #280
- exchange letter on price or volume: #183, #197
- orders received, subject only: #79, #142, #194
- exchange asks about results: #109, #172
- record date update, no text: #50, #152
- security cover certificate: #131, #278
- schedule of analyst meet: #9, #43, #69, #108, #261
- trading window closure: #163, #173
- intimation under Regulation 50(1): #27, #168
- redemption or interest confirmation: #134, #232
- change in directors, subject only: #39, #113, #192
- resignation of director, subject only: #199, #240

# Credit Desk (`creditdesk`)

An internal tool for **licensed staff at a credit repair organisation**. It is not for consumers.
It does four things:

1. **Report analysis.** Parses consumer credit report PDFs (text layer) into personal information,
   tradelines, public records and inquiries. A deterministic rules engine (`rules.yaml`) then flags entries
   that *may* be inaccurate, incomplete, outdated or duplicated. Every flag cites the report page and the
   exact text it is based on.
2. **Complaint preparation.** For flags that staff have confirmed, it drafts a factual first-person narrative
   from the report facts and the client's own statement. Staff edit and approve it. Narratives that look
   templated across clients get a warning. It then builds a ZIP package (narrative PDF, client
   authorization form, supporting-documents checklist, cited report pages, manual submission steps) that
   **staff submit by hand** on the CFPB portal.
3. **Tracking.** CFPB complaint IDs, the 15-day and 60-day company response dates, company responses,
   an outcome per item, overdue alerts and a full audit log.
4. **Client communication.** Stage updates, answers to common questions from a fixed approved library,
   document requests and hand-off to staff, sent over SMS or email through GoHighLevel. By default every
   outgoing message waits for staff approval.

It runs on its own (standalone FastAPI app with synthetic demo data) or as a **Tooldesk plugin**
(key `creditdesk`).

> **Status (honest):** working prototype with 68 passing tests. The parser has only ever seen the
> synthetic reports bundled here. No real credit report, CFPB account, GoHighLevel account or Claude API
> was used while building it. See [Limitations](#limitations).

## Screenshots

| Dashboard | Client report and flags |
|---|---|
| ![dashboard](docs/screenshots/dashboard.jpg) | ![client](docs/screenshots/client-report.jpg) |
| **Flag with evidence + template warning** | **Open flag awaiting review** |
| ![flag](docs/screenshots/flag-similarity.jpg) | ![flag open](docs/screenshots/flag-open.jpg) |
| **Complaint tracking (overdue)** | **Inbox: messages awaiting approval** |
| ![complaint](docs/screenshots/complaint.jpg) | ![inbox](docs/screenshots/inbox.jpg) |
| **Admin: alerts, roles, rules, audit** | **Phone (390 px)** |
| ![admin](docs/screenshots/admin.jpg) | ![phone](docs/screenshots/phone-client.jpg) |

All names, creditors and reports in the screenshots are fictional.

## Compliance design choices (and why)

The aim is to help staff dispute errors, not to get accurate information removed.

* **Flags need evidence, and accurate negatives are never flagged.** Rules fire only on (a) a concrete
  inconsistency inside the report, such as a closed non-charged-off account with a balance above its limit,
  a "paid" account that still shows a balance, the same account listed twice by one bureau, bureaus
  disagreeing on status, or an original creditor still showing a balance after the debt was sold;
  (b) a legal reporting-period limit (FCRA §605(a): 7 years from 180 days after the delinquency began,
  10 years for bankruptcies); (c) a missing required date (FCRA §623(a)(5)); or (d) the **client's own
  explicit answer** ("I did not apply for this inquiry", "this address is not mine"). A late payment,
  charge-off, repossession, collection or bankruptcy that is consistent and inside its period is never
  flagged. The synthetic set includes 9 such accurate-negative decoys. One example is a repossession whose
  DOFD is exactly 7 years old: a naive "7 years" rule would flag it, but the 180-day grace period
  means it is still reportable. The obsolescence explanation also reminds staff of the §605(b) exceptions.
* **Staff decide.** A flag starts as "to review". Staff must **confirm** it with a written note of what
  they checked, or **dismiss** it as accurate. Narratives can only be drafted for confirmed flags.
* **Narratives are factual and reviewed.** The draft states only the report facts plus the client's own
  words, and asks for an investigation and correction. It does not claim the item is false or make legal
  threats. A placeholder blocks approval until the client's statement is added. Any edit sends the
  narrative back to draft, and editing after approval blocks the package until it is approved again.
* **Templated narratives are detected.** Each narrative is compared (5-word shingles, numbers masked) with
  every other client's narratives in the same workspace. At ≥ 50 % similarity, approval is blocked until
  staff rewrite it or tick an explicit acknowledgement, which is recorded in the audit log.
* **No automated CFPB submission and no CAPTCHA or identity workarounds.** The CFPB portal is meant for
  consumers and their authorised representatives. It has no public filing API for this use, and it uses
  identity checks on purpose. Automating it would misrepresent who is filing and could create bulk
  "complaint mill" filings. So the tool stops at a downloadable package with step-by-step manual
  instructions. Staff then record the complaint ID the portal gives them. The manifest states
  `"automated_submission": false`.
* **Client messaging is approval-first.** Bot replies come from a fixed answer library. Nothing is
  generated freely. The bot never promises removal: the "guarantee" answer says that accurate information
  can stay. Fees, cancellations, legal questions and anything unrecognised are handed off to staff.
  "STOP" opts the client out and blocks further sends. The optional `bot_auto_reply=on` setting lets only
  the fixed FAQ answers send without approval.
* **Data protection.**
  * Every uploaded file is Fernet-encrypted before storage, using the workspace `storage_key` setting.
  * Uploads are refused when no key is set, so nothing is ever stored unencrypted.
  * SSN and year-of-birth lines are skipped by the parser.
  * Every query is filtered by `workspace_id`, and tests check that this isolation holds.
  * Document downloads are written to the audit log.
* **No client data for model training.** The LLM is optional and off unless credentials are set. It only
  summarises and makes first drafts; it never decides flags. It receives only the masked facts for one item
  (account last 4, no SSN/DOB) and the client statement. Drafts that contain numbers not in the input are
  rejected, and the rule-based draft is used instead. Anthropic's commercial API terms say API inputs are
  not used for training by default, but check your own agreement.
  `CREDITDESK_NO_LLM=1` disables the LLM entirely.

## Roles

Tool roles are stored in `creditdesk_members`. By default, platform owner/admin → **admin**,
member → **specialist** and viewer → **readonly**. Admins can override roles on the Admin page. A platform
viewer can never be raised above readonly.

| | readonly | specialist | admin |
|---|---|---|---|
| View clients, flags, complaints | ✓ | ✓ | ✓ |
| Upload/download documents, review flags, edit/approve narratives, build packages, approve messages | | ✓ | ✓ |
| Admin page (error alerts, audit log, roles, rules) | | | ✓ |

## Run it

```bash
uv sync
uv run python -m creditdesk                 # standalone on http://127.0.0.1:8802 with seeded demo data
# or
uv run uvicorn creditdesk.app:create_app --factory --port 8802
```

Standalone mode creates `var/creditdesk_demo.db` and a dev encryption key in `var/.creditdesk-dev-key`
(both gitignored). It then seeds three fictional clients:

* Avery Quillfeather: all flags confirmed and narratives approved; one complaint was submitted 20 days ago
  and is now overdue.
* Corin Maplestone: narratives in draft, one of them with a template warning.
* Dessa Ironvale: fresh flags, a document request and a hand-off.

`CREDITDESK_DEV_ROLE=viewer|member|owner` switches the dev user's platform role.

Other commands:

```bash
uv run pytest                                # 68 tests, no network
uv run python -m creditdesk eval             # synthetic precision/recall against the answer key
uv run python -m creditdesk gen-samples samples   # write the 3 synthetic PDFs + answer_key.json
uv run python -m creditdesk gen-key          # new Fernet key for the storage_key setting
uv run python -m creditdesk tick             # run the periodic deadline check once (standalone DB)
```

## Synthetic eval

`samples/` contains three generated (reportlab) PDFs, `answer_key.json` and `client_answers.json`.
They hold 14 planted issues across all 10 rules and 9 accurate-negative decoys.

```
overall: tp=14 fp=0 fn=0 precision=1.000 recall=1.000
accurate negative decoys flagged: 0 of 9
```

The rules and the synthetic reports were written together by the same author, so this score shows that
the pipeline works end to end (PDF → parser → rules → item matching). **It is not a measure of accuracy on
real reports.** No real report has been tested.

## Rules (`src/creditdesk/rules.yaml`)

| id | category | fires when |
|---|---|---|
| duplicate_tradeline | duplicate | same bureau + creditor + last 4 + open date + type listed twice |
| closed_balance_over_limit | inaccurate | status "closed", not charge-off/collection/repossession, balance > limit |
| paid_status_with_balance | inaccurate | status paid/settled with balance > 0 |
| obsolete_negative | outdated | report date > DOFD + 180 days + 7 years |
| obsolete_public_record | outdated | bankruptcy > 10 years, other records > 7 years |
| missing_required_dates | incomplete | no open date, or collection/charge-off without DOFD |
| cross_bureau_status_conflict | inaccurate | one bureau derogatory, another paid/current/closed for the same account (flags the derogatory side) |
| double_balance_after_transfer | duplicate | transferred/sold account with balance while a collector reports it (same original creditor) with balance |
| unrecognized_inquiry | inaccurate | hard inquiry the client marked "not mine" |
| personal_info_disputed | inaccurate | name/address/employer the client marked "not mine" |

Rules can be switched off (`enabled: false`) and their parameters tuned in YAML. Checks are Python
functions named in the YAML.

## Tooldesk plugin

* Entry point: `[project.entry-points."tooldesk.plugins"] creditdesk = "creditdesk.plugin:PLUGIN"`
* `key="creditdesk"`. All tables are prefixed `creditdesk_` and carry `workspace_id`.
* Nav: Dashboard `/`, Clients `/clients`, Complaints `/complaints`, Inbox `/inbox`, Admin `/admin`
* Settings:

  | setting | type | purpose |
  |---|---|---|
  | `storage_key` | secret, required | Fernet document key |
  | `org_name` | | name on the authorization form |
  | `ghl_api_token` | secret | GoHighLevel API token |
  | `ghl_location_id` | | GoHighLevel location |
  | `ghl_pipeline_id` | | GoHighLevel pipeline |
  | `ghl_stage_map` | JSON | stage → pipelineStageId |
  | `webhook_token` | secret | checks inbound webhook calls |
  | `bot_auto_reply` | `on`/`off`, default off | whether fixed FAQ answers send without approval |

* Periodic: `periodic_deadlines` creates one alert per complaint whose 15-day response window has passed.
* Public router: `POST /hooks/creditdesk/{workspace_id}/ghl/inbound`
* `seed_demo`: three fictional clients. Without a `storage_key`, PDFs are not retained; only parsed data is kept.
* CSRF: every POST form renders `{{ csrf_input() if csrf_input is defined else "" }}`. The host can also
  supply `ctx.extra["csrf_input"]` or `request.state.csrf_input`.

## JSON API (same auth as the UI, under the mount prefix)

| method | path | description |
|---|---|---|
| GET | `/api/clients` | list clients (id, name, stage, channel, handoff, opted_out) |
| GET | `/api/clients/{id}` | one client |
| GET | `/api/clients/{id}/flags` | flags with category, explanation, evidence `[{page,text}]`, status |
| GET | `/api/complaints` | complaints with CFPB ID, submitted date, response and final-response due dates |
| POST | `/api/complaints/{id}/submission` | JSON `{"cfpb_complaint_id": "...", "submitted_on": "YYYY-MM-DD"}`: record a manual submission (specialist+; requires a built package) |
| GET | `/api/rules` | active rule list |

Webhook: `POST /hooks/creditdesk/{workspace_id}/ghl/inbound`
* Header `X-Creditdesk-Token: <webhook_token>`.
* Body: GoHighLevel InboundMessage fields `contactId`, `body` and `messageType`.
* The message is matched to a client by GoHighLevel contact ID within that workspace only.
* The bot reply is queued for approval.

## Integrations

| integration | needs | status |
|---|---|---|
| GoHighLevel API v2: contacts upsert, opportunity create + stage update, conversation messages (SMS/Email) | private integration token + location id (+ pipeline id, stage map) | written from official docs, tested with mocked responses (`httpx.MockTransport`), not run live |
| GoHighLevel inbound webhook | a GoHighLevel workflow that POSTs inbound messages with the shared token header | shared-token check written here; GoHighLevel's own webhook signature verification is **not** implemented. Tested with mocked requests, not run live |
| Claude (anthropic SDK, `CREDITDESK_MODEL`, default `claude-opus-5-5`) | `ANTHROPIC_API_KEY` | optional summaries and narrative drafts. Tested only with a fake client; no real API was ever called. Without credentials everything is rule-based and labelled so |
| CFPB portal | a person | **intentionally not integrated**: manual submission only |

## Limitations

* **Parser scope:** it supports one line-oriented layout (the one the synthetic generator produces).
  Real Equifax, Experian, TransUnion and aggregator PDFs each need their own adapter, and none is written
  yet. Scanned PDFs have no text layer, and OCR is out of scope: they produce a warning plus an admin alert.
* Rules cover common, checkable problems only. They do not check payment-history grids month by month,
  re-aged DOFDs, mixed files, or the §605(b) dollar and salary exceptions (staff are reminded about these).
* Deadlines use the general CFPB timings (15 days, 60 days for a final response). Direct bureau disputes
  under FCRA §611 (30/45 days) are not tracked separately.
* Encryption key rotation is not implemented. If the key is lost, the stored documents cannot be read.
* The standalone mode has one demo workspace and no login. Authentication, CSRF and plan limits come from
  the Tooldesk host.
* There are no Alembic migrations. Tables are created with `metadata.create_all`.
* This software does not give legal advice. Organisations remain responsible for CROA and state
  credit-services law compliance (for example the no-advance-fee rules and cancellation rights). The bot
  hands any fee or cancellation question to staff.

## License

MIT

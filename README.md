# Backbone

Tax tools for people paid in equity (RSUs, ESPP). Live at https://usebackbone.one.

- **Year-end check** (`/`): projects the full-year federal and state return from a pay stub and says what to pay before January 15.
- **Filing guide** (`/filing`): corrects RSU and ESPP cost basis from a 1099-B and produces the Form 8949 lines.
- **2027 W-4 planner** (`/w4`), **ESPP sell-or-hold** (`/espp`), **RSU state split after a move** (`/moved`), **excess Social Security** (`/social-security`).
- **Full report** (`/report`): printable CPA-ready report built in the browser from the year-end check and filing guide. **Not for sale.** Payments are off behind `PAYMENTS_ENABLED` in `config.js` (default `false`); the $49 button is a demand test that logs an anonymous click (time, page, referring site) and offers an optional email.
- **Vest reminders** (`/reminders`): saves a vest schedule; a daily cron emails a week before each vest.
- **CPA match** (year-end result, `/pros`): lead capture for referrals.
- **Company pages** (`/rsu/<slug>`): generated from `scripts/companies.js`.
- **Accuracy** (`/accuracy`): published test cases, generated from the engine at build time.

## Layout

| Path | What it is |
| --- | --- |
| `tax.js` | Year-end tax engine (pure functions, browser + Node) |
| `basis.js` | Cost-basis engine for RSU/ESPP sales |
| `tools.js` | Excess Social Security, ESPP sell-or-hold, RSU sourcing after a move |
| `w4.js` | 2027 withholding planner (W-4 line 4(c), RSU election, estimate schedule) |
| `stub-parse.js` | Pay-stub reader: turns positioned text (from pdf.js or Tesseract OCR) into form values |
| `site/pages/` | Page bodies with a front-matter comment (title, description, path, nav) |
| `site/partials/` | Shared head, header and footer |
| `site/assets/` | Styles, page scripts, icons |
| `scripts/build.js` | Builds `public/` (the deployed output) |
| `scripts/cases.js` | Test cases shown on the accuracy page |
| `scripts/companies.js` | Company RSU pages |
| `api/` | Vercel functions (Vercel Blob): signup, demand tracking, leads, vest reminders, unsubscribe, daily reminder cron |

## Commands

```sh
npm install
node test.js && node test-basis.js && node test-w4.js && node test-tools.js && node test-offers.js   # engine + money-switch tests
node test/stub.test.mjs              # pay-stub PDFs -> parser
node test/ocr.test.mjs               # pay-stub images -> OCR -> parser
node test/make-stubs.js              # regenerate sample stubs (needs Playwright)
node scripts/build.js                # writes public/
node test/e2e.mjs                    # browser test of public/ (Playwright + Chromium; build first)
BASE_URL=https://usebackbone.one node test/e2e.mjs   # same browser test against production
node --env-file=.env.local scripts/report-stats.mjs [--days 7]   # report demand counts (after: vercel env pull .env.local)
```

First time running the browser test outside a machine that already has Chromium: `npx playwright install chromium`.

### Automated testing

- `.github/workflows/ci.yml` runs on every push and pull request: engine tests, pay-stub tests, build, then `test/e2e.mjs` against `public/` served locally.
- `.github/workflows/smoke.yml` runs every 6 hours (and on manual dispatch from the Actions tab) against https://usebackbone.one: `test/e2e.mjs`, plus `GET /api/lead` → 405, `GET /api/cron-reminders` without auth → 401, `/sitemap.xml` → 200. On failure it opens an issue labeled `smoke-failure`, or comments on the open one. It never submits forms or POSTs to the APIs, since those write real records.

`test/e2e.mjs` loads each tool page at 375px, fills sample inputs, and checks that the result figure renders, no script errors are thrown, and nothing scrolls sideways.

Pay stubs are read entirely in the browser: digital PDFs through pdf.js, photos and scans through Tesseract OCR. Both are self-hosted under `public/assets/vendor/`, so no file or text leaves the device.

Vercel serves `public/` (see `vercel.json`) and the functions in `api/`. Signups and events are stored in the private Blob store `usebackbone-signups`.

### Environment variables (Vercel project)

| Name | Needed for |
| --- | --- |
| `BLOB_READ_WRITE_TOKEN` | All storage (set by the Blob integration) |
| `RESEND_API_KEY` | Sending reminder, confirmation and lead-notification emails. Without it everything still saves; emails are skipped. |
| `EMAIL_FROM` | Optional sender, default `Backbone <reminders@usebackbone.one>` (domain must be verified in Resend) |
| `NOTIFY_EMAIL` | Optional address for lead notifications, default the contact address |
| `CRON_SECRET` | Authorizes Vercel Cron: `/api/cron-reminders` (daily 15:00 UTC) and `/api/cron-digest` (weekly business digest to the owner, Mondays 16:00 UTC) |

## Money switches

Backbone is free this tax season and takes no money. Every income path is built but switched off in `config.js`
(the only place any of them can be turned on). `node test-offers.js` (run in CI) fails if any switch is on by default
or if a half-configured offer would render. Each needs a compliance check before it's turned on.

| Path | Switch | Also needs | Where it shows |
| --- | --- | --- | --- |
| $49 report | `PAYMENTS_ENABLED` | `REPORT_CHECKOUT_URL` (Stripe Payment Link) | Year-end result |
| Savings referral | `AFFILIATES_ENABLED` | `SAVINGS_OFFER` | Year-end result (balance ≥ $100), vest reminder emails |
| Tax software referral | `AFFILIATES_ENABLED` | `TAX_SOFTWARE_OFFERS` | Filing guide result |
| CPA/advisor lead fees | `LEAD_FEES_ENABLED` | `PARTNERS` | Fee disclosure on the CPA form; matching partners in the owner's lead email |
| Partner widget | `EMBED_ENABLED` | Partners paste the snippet from `/partners` | Partner sites (`/assets/embed.js`, flag baked in at build) |
| Backbone Plus | `PLUS_ENABLED` + `PAYMENTS_ENABLED` | `PLUS_CHECKOUT_URL` | `/plus` (noindex; email waitlist while off) |
| Email sponsor | `SPONSOR_ENABLED` | `SPONSOR` | Footer of vest reminder emails |

Referral links carry `rel="sponsored"` and the disclosure text from `config.js`. Paying or being paid for adviser
referrals can fall under the SEC marketing rule; check before enabling lead fees or the widget for RIAs.

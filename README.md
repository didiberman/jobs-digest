# 🛰️ Jobs Digest

**A job search that runs while you sleep.** Every few days it searches LinkedIn, Indeed and local job boards in the countries you pick, has an AI review shortlisted ads against *your* profile, and emails you a short ranked list of the ones worth applying to.

It works for any kind of job: platform engineering, product design, data science, nursing, anything the boards list. You set the search from a small password-protected dashboard: no code, no redeploys.

![Digest email](docs/email.png)

- **Any of 35 countries:** LinkedIn and Indeed everywhere, plus Reed (UK), Dice (US), SEEK (AU/NZ), StepStone, XING, Welcome to the Jungle, six remote-only boards, and [Arbeitnow](https://www.arbeitnow.com)'s free feed of employer career pages across Europe.
- **AI that reads the ads for you:** it checks whether a job is really remote, whether you can do it from your country, whether it needs a language you don't speak or a security clearance, and how well it fits you (0–10). Then it explains why in one line.
- **Fewer repeats.** it remembers what you've seen, across boards and countries.
- **Cheap to run:** about $0.40 per run at default settings (almost all of it scraping; the AI review is about 3 cents), with email alerts before an account runs dry.
- **Deploys itself:** push to `main` and GitHub Actions rebuilds only the part you changed, with no cloud keys stored in GitHub.

> 🤖 **Setting this up with an AI coding agent?** Point it at this file. [Set it up](#set-it-up) is written as a runbook: it lists what to ask you, in order, and the exact commands to run.

---

## How it works

```mermaid
flowchart LR
    S[⏰ Cloud Scheduler<br/>daily] --> W
    D[🖥️ Dashboard<br/>Run now] --> W
    W[⚙️ Worker<br/>Cloud Run job] -->|one run per keyword,<br/>in parallel| A[🕸️ Apify job-board scraper]
    A --> K[🔎 Keyword pass<br/>free, instant]
    K --> AI[🤖 AI review<br/>OpenRouter]
    AI --> E[📬 Email digest]
    AI --> G[(🗂️ Cloud Storage<br/>settings · memory · last digest)]
    G <--> D
```

A run goes through four steps, each narrowing the ads down further:

1. **Scrape.** For each country and keyword, the worker starts an [Apify job-board scraper](https://apify.com/centorprat/multi-job-board-scraper) run, in parallel. Boards can be asked for remote jobs only, and titles you never want ("junior", "intern") are skipped before you pay for them. The remote boards return the same worldwide ads whatever the country, so they are searched once per run, not once per country. Alongside, the worker reads the last week of [Arbeitnow](https://www.arbeitnow.com)'s free feed (about 4,000 ads, under a minute, no Apify cost); it has no search, so the keyword pass does the picking. If a run or the feed is cut short, whatever it collected is still used.
2. **Keyword pass (free).** Your own rules drop obvious misses: the title must contain one of your terms, the ad must mention one of your must-have skills, and skill matches earn points. On-site ads, roles above your monthly office limit and ads that require heavy travel (30%+), ads limited to countries or regions you aren't searching, and anything older than your window are dropped too. Language and clearance rules only drop hard requirements: "German is a plus" stays in, and a basic BPSS check isn't treated as a clearance. The dashboard shows how many ads each rule dropped, so you can see when a rule is too strict.
3. **AI review.** Ads up to the configured review limit are read by an LLM through [OpenRouter](https://openrouter.ai) (any model with structured output; default `mistralai/mistral-5-flash`, see [Choosing a model](#choosing-a-model)). It answers a fixed set of questions: Is the ad in English? Truly fully remote? Workable from your country? Needs a language you don't speak? Clearance? Permanent or contract? How senior? Pay? **Fit with your profile, 0–10?** Plain code, not the model, then applies your rules to those answers. Anything the AI wasn't sure about is kept and flagged for you to check.
4. **Email.** Confirmed matches come first. *Excellent matches* score at least 8, followed by *Good matches*. *Needs verification* separates uncertain eligibility from technical fit. *Unreviewed* groups keyword-only leads. Supporting excerpts are checked against the supplied ad before display.

**It remembers.** Jobs you were emailed aren't sent again for 90 days, jobs you saved, applied to or marked irrelevant in the dashboard are never sent again, and jobs the AI rejected aren't paid for again for 30 days. Matching uses employer requisition IDs, canonical URLs and similar descriptions for matching company/title pairs. Old company/title fingerprints remain valid until expiry. Changing the profile, model or matching rules invalidates earlier AI rejections.

**When something fails, it falls back:**
- **A board fails.** the other searches carry on, and the email says what failed. The free feed keeps running when paid credit is exhausted. If every search fails, the worker records a failure and keeps the previous digest.
- **Mail fails.** The worker saves a pending delivery before sending. The next daily trigger or manual retry resumes it without another scrape. If Gmail accepted the email but the worker died before recording success, it may arrive twice. A 65-minute generation-checked lease covers the one-hour worker deadline.
- **The AI is unavailable:** ads are ranked by the keyword rules and marked *Not AI-checked*.
- **An ad tries to instruct the AI:** the AI is told ads are untrusted data, and its answers are forced into a fixed format.

## The dashboard

**Inbox** opens on your latest digest. Search by company, title, location or skill, or select **Needs verification** to focus on uncertain arrangements. The detail pane separates board metadata from excerpts and shows questions to check before applying. The inbox displays no ratings. The matching rules and email still use the configured thresholds.

Use **Save**, **Mark applied**, **Irrelevant** and **Restore** to move a job. **Undo** reverses changes made during the current page session. J/K move through jobs, S saves and X marks a job irrelevant. The personal dashboard shares decisions and reading position across signed-in devices. A separate `inbox.json` object retains snapshots of jobs you moved across digest replacements. Jobs you haven't sorted stay in the inbox for 14 days after they were found. The worker reads these decisions so that a job you sorted never comes back, even if it is listed again on another board; **Restore** lifts that. They don't send applications or train the model. Existing installations must apply the [Terraform inbox permission](infra/iam.tf) before deploying the dashboard.

**CV & applications** holds your CV and, if you like, a cover letter template (PDF, Word or text). Template text stays word for word; only instructions in square brackets, such as `[Two sentences on why this role interests me]`, are filled in for each job and checked. A letter without brackets is used as an example of your tone. Then press **Tailor CV** on any job in the inbox. About 30 seconds later the same job offers a tailored CV, a cover letter, or both as one PDF. You can also paste an ad you found elsewhere. What makes the result trustworthy:

- **Facts only come from your CV.** It is split into numbered facts, each compared word for word with your file. Employers, job titles, dates, skills, education and certificates are copied by code; the AI may only choose, order and reword your bullets, summary and projects.
- **Every line names its sources, and is checked twice.** Code refuses numbers and product names that are not in the cited facts, and facts borrowed from another job. Then a second model from a different company, which sees only the line and its sources, looks for claims that go further than the evidence.
- **Failures don't get through.** A refused line is rewritten once and checked again. If it still fails, your own wording is used, or the line is left out. No PDF exists before the check has finished.
- **You can see the proof.** Select any line to see the CV text and the ad quote behind it, edit it (then it is marked as yours, not as checked), or go back to your own wording. **Match** lists what the ad asks for and where your CV shows no clear evidence.

Email, phone and links are never sent to the AI, and requests only go to providers that don't store or train on them. Existing installations must apply the [Terraform permissions](infra/iam.tf) for `applications/` and the OpenRouter key before deploying. The worker stores each ad's full text with the job. If a board only gives a teaser (Reed does this for some ads), the page asks you to paste the ad.

**Runs** shows the next run, both account balances from worker snapshots refreshed on daily triggers and searches while active (OpenRouter also shows what your key spent today and this month, including other projects that share it), and the last run's numbers (ads scanned, passed, dropped, emailed) with a chart of which rule dropped how many. **Settings** holds every lever, with a searchable country picker, per-country board toggles, and a save bar that appears only when something changed. **Run now** and **Pause** are always at the top. Everything below applies from the next run:

| Group | Settings |
| --- | --- |
| 🗓️ Schedule and email | every *N* days · posted within *N* days · email title · recipient |
| 🔍 Search | keywords · countries · boards per country · ads per board · parallel runs · remote-only · salary-only · titles to skip |
| 🧮 Keyword pass | title terms · must-mention terms · skill points (`terraform, opentofu = 4`) · points needed |
| 🚫 Hard filters | English ad · maximum office days per month across all countries (0–3) · no language you don't speak · no required or obtainable clearance · no contract roles |
| 🤖 AI | on/off · review model and CV writing model (prices shown) · reasoning effort · minimum fit |
| 🔔 Alerts | email when Apify or OpenRouter balance drops below $X |
| 👤 Profile | who you are and what you need; the AI matches every ad against it |

The built-in defaults are a worked example (remote platform engineering in the UK and Germany). Change the profile, keywords, countries and keyword pass for your own search.

## Cost

There are **no spend caps**: a run spends what it needs, limited only by each account's balance. You get one email when a balance drops below your alert level, and one when it runs out.

| What | Rough cost |
| --- | --- |
| Apify scraping | about $0.0006 per ad scraped (≈ $0.60 for 1,000 ads) |
| AI review | about $0.0004 per ad reviewed with the default model (≈ 3 cents for 60 ads); larger models cost 10–20× more |
| Tailored CV and letter | about $0.03–0.04 per job with the default writing model |
| Google Cloud | Cloud Run, Scheduler, Storage, Secret Manager, Cloud Build: cents per month, mostly within free tiers |

Scraped ads ≈ *ads per board* × *keywords* × *boards* × *countries* (remote boards count once, not per country); that's the setting that moves the bill most. Apify's free plan includes $5 of usage a month.

### Choosing a model

Any OpenRouter model with structured output works; pick it in the dashboard. We tested several on the same 60 real ads (a UK + Germany platform-engineering search, December 2026), using a large model's answers as the reference:

| Model | Cost for 60 ads | Same keep/drop call | Notes |
| --- | --- | --- | --- |
| `~moonshotai/kimi-pro-latest` | $0.46 | reference | careful, but most of the cost is reasoning output |
| **`mistralai/mistral-5-flash`** (default) | **$0.025** | 57 of 60 | differences were borderline 4–5/10 fits only |
| `google/gemini-2.5-flash-lite` | $0.032 | 49 of 60 | called several clearly remote jobs "not remote" |
| `google/gemini-3.1-flash-lite` | $0.085 | 50 of 60 | same problem, and dearer |

For writing CVs and letters we compared eight models on one real CV and two ads. The default, `openai/gpt-6.2-sol` ($0.03–0.04 per application), wrote the most natural letters. `anthropic/claude-sonnet-5.6` was close at twice the price, `openai/gpt-6.1-terra` ($0.02) was wordier, and models under one cent mostly repeated the CV. For checking, `mistralai/mistral-5-flash` caught all 15 planted false claims among 30 lines without refusing an honest one, in two runs. That is a small test, so still read what you send.

Low reasoning effort was as good as medium for the default model. If you change the model, compare a run's *Dropped by AI* list on the dashboard with the previous one before trusting it.

---

## Set it up

This section is a runbook for a person or an AI agent. It takes about 15 minutes.

### 0. What you need

| Account | Used for | Cost |
| --- | --- | --- |
| **GitHub** | your copy of this repo; Actions deploys it | free |
| **Google Cloud** | runs the worker and dashboard, stores settings and secrets | pay-as-you-go, cents a month; billing must be enabled |
| **Apify** | scrapes the job boards | free plan has $5/month |
| **OpenRouter** | the AI review | pay-as-you-go credits |
| **Gmail** | sends the digest (via an app password) | free |
| **Cloudflare** *(optional)* | puts the dashboard on your own domain | free plan |

Use Terraform 1.13.4. Other tools on the machine running setup include `git`, [`gh`](https://cli.github.com) (logged in), [`gcloud`](https://cloud.google.com/sdk/docs/install) (logged in as a project owner), `python3`, `curl`, `jq`.

### 1. Questions to ask the user

> **Agent instructions.** Ask these questions before running anything, one group at a time. Collect secrets with a secure prompt or a file the user writes, never in chat, and never echo them back. Pass them to the scripts through the `*_FILE` variables, then delete the files. Before step 4, confirm with the user that they accept the costs above.

**About the search** (the user can change all of these later in the dashboard):
1. What kind of job, and at what level? (becomes the profile and keywords)
2. Which countries can you work from? (any of the [35 supported](shared/config.py))
3. Must it be fully remote? Must the ad be in English? Which languages do you speak? Contract roles OK?
4. A few lines about your experience and must-haves, for the profile.
5. How often should it search (every *N* days), and which email address gets the digest?

**About accounts and credentials:**

| # | Ask for | Where the user gets it | Goes into |
| --- | --- | --- | --- |
| 1 | GitHub repo name for their copy (`owner/name`) | they fork or copy this repo, or you run `gh repo create` | `GITHUB_REPO` |
| 2 | Google Cloud **project ID** with billing enabled | [console.cloud.google.com](https://console.cloud.google.com) → create a project, link billing | `PROJECT_ID` |
| 3 | Region and time zone (optional) | defaults `europe-west3`, `Europe/Berlin` | `REGION`, `SCHEDULE_TIMEZONE` |
| 4 | **Apify API token** | [console.apify.com → Settings → API & Integrations](https://console.apify.com/settings/integrations) | `APIFY_TOKEN_FILE` |
| 5 | **OpenRouter API key** | [openrouter.ai/settings/keys](https://openrouter.ai/settings/keys); add credits | `OPENROUTER_KEY_FILE` |
| 6 | **Gmail address** that sends the digest | any Gmail account with 2-step verification on | `SMTP_USER` |
| 7 | **Gmail app password** for that account | [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) | `GMAIL_APP_PASSWORD_FILE` |
| 8 | **Email address** that receives digests and alerts | anything | `EMAIL_TO` |
| 9 | **Dashboard password** they choose (8+ characters) | they make it up | `DASHBOARD_PASSWORD_FILE` |
| 10 | *(optional)* Cloudflare **domain** and **subdomain** for the dashboard | a domain already on Cloudflare, e.g. `example.com` + `jobs` | `CF_ZONE`, `SUBDOMAIN` |
| 11 | *(optional)* **Cloudflare API token** | [dash.cloudflare.com/profile/api-tokens](https://dash.cloudflare.com/profile/api-tokens) → custom token with *Account · Workers Scripts · Edit*, *Zone · Workers Routes · Edit*, *Zone · DNS · Edit* on that zone | `CF_API_TOKEN_FILE` |
| 12 | *(optional, needs 10–11)* **Google accounts** allowed into the dashboard, for a Google login in front of it | their Google email(s) | `ACCESS_EMAILS` |

Also confirm both CLIs are logged in. `gh auth status` must show admin access to the repo, so it can set secrets; `gcloud auth list` must show an account that owns the project.

### 2. Get the code

```bash
gh repo fork <this-repo> --clone --fork-name jobs-digest     # or: gh repo create <owner>/jobs-digest --private --clone, then copy the files in
cd jobs-digest
```

### 3. Set up Google Cloud and GitHub

```bash
export PROJECT_ID=my-project GITHUB_REPO=me/jobs-digest
export EMAIL_TO=me@example.com SMTP_USER=sender@gmail.com
export APIFY_TOKEN_FILE=/secure/apify OPENROUTER_KEY_FILE=/secure/openrouter
export GMAIL_APP_PASSWORD_FILE=/secure/gmail DASHBOARD_PASSWORD_FILE=/secure/dashboard
# optional: export REGION=europe-west3 SCHEDULE_TIMEZONE=Europe/Berlin DASHBOARD_URL=https://jobs.example.com
./scripts/setup-gcp.sh
```

The script enables APIs and updates secret values and GitHub settings. Follow the [Terraform runbook](infra/README.md) to create or adopt the foundation, including IAM, the scheduler and GitHub OIDC. Keep the Terraform state bucket separate from both app buckets.

### 4. Deploy

```bash
gh workflow run deploy.yml --repo "$GITHUB_REPO" -f target=both
gh run watch --repo "$GITHUB_REPO"
gcloud run services describe jobs-digest-dashboard --region=${REGION:-europe-west3} --project=$PROJECT_ID --format='value(status.url)'
```

That URL plus `/app` is the dashboard. Sign in with the password from step 1.

### 5. Optional: your own domain

```bash
export CF_API_TOKEN_FILE=/secure/cloudflare CF_ZONE=example.com SUBDOMAIN=jobs PROJECT_ID=my-project GITHUB_REPO=me/jobs-digest
./scripts/setup-cloudflare.sh
gh workflow run deploy.yml --repo "$GITHUB_REPO" -f target=worker   # so email links use the new domain
```

[`scripts/setup-cloudflare.sh`](scripts/setup-cloudflare.sh) deploys the [Worker](cloudflare/worker.js) that forwards your subdomain to the dashboard, plus its route and a proxied DNS record. It's needed because Cloud Run custom domains aren't available in every region, and a Google load balancer costs about $18 a month.

### 5b. Optional: Google login in front of the dashboard

Adds [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/applications/) so only the Google accounts in `ACCESS_EMAILS` reach the dashboard, from any network (no IP allowlist). Google login replaces password login. Free for up to 50 users.

The user does three things in the browser first; the top of [`scripts/setup-cloudflare-access.sh`](scripts/setup-cloudflare-access.sh) lists them: turn on Zero Trust and pick a team name, add two Access permissions to the Cloudflare token, and create a Google OAuth client with the redirect URL `https://<team>.cloudflareaccess.com/cdn-cgi/access/callback`. Then:

```bash
export ACCESS_EMAILS=me@gmail.com GOOGLE_CLIENT_ID=... GOOGLE_CLIENT_SECRET_FILE=/secure/google-client-secret
./scripts/setup-cloudflare-access.sh          # plus CF_API_TOKEN_FILE, CF_ZONE, SUBDOMAIN, GITHUB_REPO from step 5
gh workflow run deploy.yml --repo "$GITHUB_REPO" -f target=dashboard
```

Visitors then see a dark entry page at `/` with one **Continue with Google** button (the logo is [`dashboard/templates/_logo.html`](dashboard/templates/_logo.html); swap in your own). Only `/app`, the dashboard, is behind the Google login, and there is no password step. After the redeploy the dashboard also refuses any request without a valid Access login, so its `run.app` address can't be used to skip it. **Sign out** ends the Google session too.

### 6. Make it yours and check it works

1. **In the dashboard:** replace the **profile**, **keywords**, **countries**, **keyword pass** terms and **email title** with the answers from step 1, then save.
2. **Press Run now.** A run takes about 5–15 minutes, then the digest email arrives and the dashboard shows the leads.
3. **Things to check:**
   - The email arrived (check spam the first time).
   - *Dropped by AI* on the dashboard shows sensible reasons.
   - The worker snapshot shows on the dashboard.

**If something goes wrong:**
- **The deploy fails with a permissions error:** check the Terraform plan and the release roles. IAM changes can take a minute to apply.
- **No email:** check the job logs with `gcloud logging read 'resource.type="cloud_run_job"' --project=$PROJECT_ID --limit=50`.
- **The AI says "not workable from country" too often:** spell out where you can work in the profile.

---

## Shipping changes

Push to `main` and GitHub Actions deploys **only what changed**:

```mermaid
flowchart LR
    P[git push main] --> C{what changed?}
    C -->|worker/| T[tests]
    C -->|dashboard/| T
    C -->|shared/ · build · workflow| T
    C -->|docs, tests, scripts, cloudflare/| X[nothing deployed]
    T --> BW[build + deploy worker<br/>job]
    T --> BD[build + deploy dashboard]
```

Each part gets its own image, built by Cloud Build from the exact commit and deployed by digest. If `main` has moved on by the time a deploy job runs, that job skips itself. Pull requests use a read-only verification workflow. Only release jobs can request an OIDC token. GitHub signs in to Google Cloud with OIDC, so there are no keys to leak. Account-specific values live in repository secrets and are masked in public Actions logs.

## What's where

```
worker/            the search: scrape → keyword pass → AI review → email   (Cloud Run job)
  main.py            run flow, Apify client, keyword pass, alerts
  ai.py              OpenRouter prompt, answer schema, keep/drop rules
  digest_email.py    the HTML and plain-text email
dashboard/         inbox, CV & applications, settings                      (Cloud Run service)
  applications.py    routes and storage for CVs and applications
  cv_tailor.py       CV facts, writing prompts, and the two checks
  cv_pdf.py          the PDF layout
shared/config.py   every setting: defaults, limits, supported countries and boards
infra/             Terraform foundation, access policies and schedule
scripts/           one-time setup for Google Cloud + GitHub, and Cloudflare
cloudflare/        Worker that serves the dashboard on your domain
tests/             unit tests (run in CI before every deploy)
```

**Dashboard security:**
- **Google login (optional):** with Cloudflare Access set up, only allowed Google accounts get through, the app checks Cloudflare's signed token on every request, and the password is no longer asked for.
- **Password:** only a salted scrypt hash is stored. To change it, re-run `setup-gcp.sh` with a new `DASHBOARD_PASSWORD_FILE`.
- **Sessions:** last 12 hours.
- **Logins:** rate-limited.
- **Forms:** every form carries a token so other sites can't submit them for you.

## Running the tests

```bash
pip install -r worker/requirements.txt -r dashboard/requirements.txt
python -m unittest discover -s tests -t .
```

## Known quirks

- **Arbeitnow** is free for personal use and asks for a link back to [arbeitnow.com](https://www.arbeitnow.com); for commercial use, contact them. Its feed is only roughly in date order and rate-limits fast paging, so the worker pauses between pages and keeps what it has if it's cut off. In testing it added about a dozen good matches a week that LinkedIn and Indeed didn't have.
- **StepStone** was blocking the scraper (HTTP 403) when last tested, so leave it off unless you check it works.
- **LinkedIn** works but is the slowest board. Keep parallel runs on.
- **Remote boards** (Himalayas, Jobicy and others) don't filter by country, so the AI's "workable from your country" check matters most for these ads.
- **Reed's remote-only filter doesn't hold:** in a test run, 187 of 234 Reed ads were hybrid or on-site. They're dropped for free, but you still pay to scrape them.
- **LinkedIn rarely says whether a job is remote,** so many LinkedIn ads arrive flagged "Confirm fully remote".
- **Some boards ignore the scraper's date filter.** The worker's own posted-within check catches those.
- **Some models don't accept a `temperature` setting** (Mistral 5 Flash among them), and OpenRouter then refuses the request. The worker notices, retries without it, and carries on.

## License

[MIT](LICENSE)

# Startup City tester (step 2)

One URL in, one agent report out.

## Setup (once)
    python -m venv venv && source venv/bin/activate      # Windows: venv\Scripts\activate
    pip install -r requirements.txt
    playwright install chromium
    export ANTHROPIC_API_KEY=your_key                    # Windows: set ANTHROPIC_API_KEY=your_key

## Run
    python tester.py https://your-site.com --skip-verify      # test your OWN site locally
    python tester.py https://your-site.com --verify-token T   # with ownership proof (for the real product)
    python tester.py --ask "Pricing pe kyun ruke?" --agent Riya

Output in `run/`: `report.json` (summary, scores, per-agent notes, `feed` for the city's live feed,
raw `observations`), plus `desktop.jpg`, `after_cta.jpg`, `mobile.jpg`.

## What it does
Opens the page (desktop, then mobile) -> collects headings, buttons, forms, console errors, failed requests,
load timing, up to 8 internal link checks, and clicks the first call-to-action LINK (never buttons, never forms)
-> sends observations + screenshots to Claude with `skill/SKILL.md` -> saves the report.
`--ask` answers only from the saved report.

## Safety built in
- Only http/https. Localhost, private and link-local addresses are blocked, including for every request the page makes.
- Ownership proof (meta tag `startup-city-verify` or `/.well-known/startup-city.txt`) unless `--skip-verify`.
  In production, never allow `--skip-verify`.
- No logins, no payments, no form submissions.

## Known gaps
- DNS rebinding is only partly covered; in production also run the browser in a network-isolated container.
- Public pages only. Add per-run cost limits and a queue before opening it to other users.
- Reports are polled every 2.5 s (not streamed yet). Jobs live in memory; saved reports survive restarts.

## Step 3: city page + API (new)
    pip install -r requirements.txt
    export ANTHROPIC_API_KEY=your_key
    export ALLOW_SKIP_VERIFY=1          # LOCAL testing only. Never set this on a public server.
    python api.py                       # then open http://127.0.0.1:8000

In the city: pick a building -> "+ Apna startup is building me lagao" -> name + pitch + your site URL
-> agents test the real site; scores, summary and live feed fill in from the real report.
"Ask the agents" then answers from the saved report. Leave "Verify token" empty only for your own site locally.

API: `POST /api/runs` {url, verify_token?, skip_verify?} -> {id}; `GET /api/runs/{id}` -> status / report;
`POST /api/runs/{id}/ask` {agent, question} -> {answer}.
Limits: 2 browsers at once, MAX_RUNS_PER_DAY (default 20). The published claude.ai demo page cannot reach this API
(its network access is blocked); use the city.html served by api.py.

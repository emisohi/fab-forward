# Fab Forward · Duke FinTech534

**Build the Fab or Wait? How Interest Rates and Demand Shape Semiconductor Investment**

This is a deployable version of Emi Sohi's finance dashboard. It includes the interactive factory valuation, a production-based 12-month demand forecast, chronological historical evaluation against two benchmarks, and a daily refresh-and-publish workflow.

## Current activation status

The code is complete, but this package has **not been deployed and no daily job has been activated**. The included standalone preview contains dated observations. GitHub and hosting connections are disabled in the originating ChatGPT workspace, so deployment needs the one-time account setup below. Saving or opening the HTML file does not activate a schedule.

## One-time setup: GitHub Pages

1. Create a **public** GitHub repository named `fab-forward`, using `main` as the default branch.
2. Upload this folder's **contents** to the repository root, including `.github/workflows/refresh-and-publish.yml`, `data`, `scripts`, `site`, and `tests`. Do not upload the ZIP as a single file. If hidden folders are omitted by a file picker, create `.github/workflows/refresh-and-publish.yml` in GitHub's file editor and copy its exact contents.
3. In the repository, open **Settings → Pages → Build and deployment → Source**, and select **GitHub Actions**.
4. Open **Actions → Refresh data and publish Fab Forward → Run workflow** on `main`. If the initial upload triggered a run before Pages was enabled, rerun it now.
5. When the workflow succeeds, open the URL shown in the deployment step or Settings → Pages. It will usually be `https://YOUR-USERNAME.github.io/fab-forward/`.

After activation, the same workflow checks all sources daily at **22:17 UTC** (5:17 p.m. Eastern standard time / 6:17 p.m. Eastern daylight time). GitHub can delay scheduled runs. The page's timestamps describe what actually ran; the schedule is not a guaranteed exact publication time.

Public GitHub Pages repositories are supported by GitHub Free. If an organization disallows Pages, Actions, or workflow writes, use a personal repository where you can enable those features.

## No API keys required by default

- Treasury yield, manufacturing utilization, and production history: public FRED CSV downloads.
- Texas industrial electricity price: EIA's public Electric Power Monthly Table 5.6.A.

If a public endpoint blocks the runner or changes format, the page retains the last valid values and displays a warning. For an API route instead, optionally add private **repository Actions secrets** named `FRED_API_KEY` and/or `EIA_API_KEY`; the workflow already reads them. Do not paste API keys into source files, the website, or a public issue.

## What updates

| Input | Source | Publication cadence | Result |
|---|---|---|---|
| 10-year Treasury yield | FRED `DGS10`, Federal Reserve H.15 | Business days | Default debt cost, WACC, NPVs, break-even utilization |
| Industry utilization | FRED `CAPUTLG3344S`, Federal Reserve G.17 | Monthly | Industry context and observation date |
| Industry production | FRED `IPG3344S`, Federal Reserve G.17 | Monthly, with revisions | Demand forecast, historical evaluations, charts, exports |
| Texas industrial electricity | EIA Table 5.6.A, or EIA retail-sales API for TX / IND | Monthly, with revisions | Default electricity price and operating cash-flow calculations |

Every source is **checked daily**; monthly observations do not change daily. The site does not claim to have a new observation just because a check succeeded. Treasury and electricity inputs remain editable for scenario analysis. Industry output forecasts do not automatically set one hypothetical factory's long-term utilization or selling price.

## How the pipeline works

1. `scripts/refresh.py` fetches sources independently, validates dates, units/column identities, bounds, and production-history continuity, and rejects regressions to older observation dates.
2. Each source keeps separate latest-attempt and last-success timestamps. A failed source preserves its own last-good observations; other successful sources can still update.
3. `data/latest.json` is replaced atomically. The daily workflow commits that cache to `main`, preserving last-good values and a source-revision/check audit trail across runs.
4. `scripts/build.py` embeds the validated cache and production history in one standalone `dist/index.html`. No browser credentials, external JavaScript, or browser-to-data-provider requests are needed.
5. The workflow verifies the rendered page and publishes it through GitHub Pages. The browser recalculates the factory model and demand evaluation from the embedded data when the page opens.

A partial refresh publishes a degraded but usable page with a visible warning. A build/deploy failure leaves the prior published site in place. The browser warns if the last job attempt is over 36 hours old, and separately flags unusually old observation dates (Treasury 7 days, manufacturing 90 days, electricity 150 days). These are freshness heuristics, not statements that a provider missed a promised release.

## Verification at handoff

Fourteen Python validation/recovery tests and the Node-based dashboard checks pass. The checks exercise both demand-chart views, CSV export, next-month forecast updates, stale-job notices, and financial sensitivities. They do not substitute for a visual browser check. Direct FRED and EIA downloads returned HTTP 403 in the originating restricted execution environment, so a successful provider fetch and public deployment remain to be verified by the first GitHub Actions run. The preview therefore stays explicitly labeled as a snapshot awaiting activation.

## Research method

The demand proxy is semiconductor and other electronic component production (NAICS 3344), not orders or sales. Two log-growth features (3 and 12 months) feed a ridge regression with fixed penalty 10, trained on the last 120 completed 12-month outcomes at each origin. Evaluation begins with January 2014 origins and compares the regression with repeated trailing growth and no production change. It uses the current revised-history snapshot, not original publication vintages; overlapping targets are not independent trials. The website reports benchmark wins honestly.

The production index may be rebased by its publisher. Models use growth ratios, and the outlook chart normalizes the latest observation to 100; raw index exports are labeled as the source scale rather than hard-coding a base year.

## Local verification

Python 3.12 and Node 22 or newer are sufficient; no package installation is required.

```sh
python3 -m unittest discover -s tests -v
python3 scripts/build.py
node tests/test-site.cjs dist/index.html
```

To fetch observations manually:

```sh
python3 scripts/refresh.py
python3 scripts/build.py
```

Opening `dist/index.html` works offline after a build. A manual local refresh does not claim that a hosted schedule is active.

## Troubleshooting

- **Snapshot / activation pending:** no GitHub Actions refresh has run for this cache. Complete the one-time setup.
- **Refresh warning:** inspect the data panel for failed or old sources. The workflow log has source-level warning annotations without credentials.
- **The public table parser fails:** EIA may have changed its layout. Fix the parser or add an EIA API key; the cache remains intact meanwhile.
- **Cache commit is denied:** allow the workflow to write repository contents; branch protection can require a different cache-storage strategy. Do not weaken unrelated organization controls.
- **Pages configure/deploy fails:** check Pages source is GitHub Actions, Pages is available for the account, and the `github-pages` environment permits `main`.
- **No scheduled runs:** the workflow must be on the default branch. GitHub may disable scheduled workflows in inactive public repositories; re-enable it in Actions. The site will warn when a job has not checked in for 36 hours.
- **Another commit arrives during a run:** a safe non-fast-forward cache push can fail rather than overwrite repository changes; rerun on current `main`.

## Sources and platform documentation

- https://fred.stlouisfed.org/series/DGS10
- https://fred.stlouisfed.org/series/CAPUTLG3344S
- https://fred.stlouisfed.org/series/IPG3344S
- https://fred.stlouisfed.org/docs/api/fred/series_observations.html
- https://www.eia.gov/electricity/monthly/epm_table_grapher.php?t=epmt_5_6_a
- https://www.eia.gov/opendata/documentation.php
- https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages
- https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule

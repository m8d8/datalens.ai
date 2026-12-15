# Monitoring data with daily drift checks

Run Datalens after every load. It compares today's data with what it has learned is normal, writes a report, and **exits with a code your pipeline can act on**. You get told when something changes, and why, before the people who use the data find out.

Two kinds of change are watched:

| | **Schema drift** | **Data drift** |
|---|---|---|
| Question | Did the *shape* of the data change? | Did the *values* of the same rows change? |
| Catches | Fields added, removed, renamed or retyped; coverage (filled %) and category mix shifting; row counts jumping; new values; broken foreign keys; health and quality scores falling | One cell edited, a column blanked or back-filled, a value rewritten, rows added or removed |
| Misses | A value changed from `A` to `B` on one row (counts and shape are the same) | Nothing about shape: that is what schema drift covers |
| Where | **Health → Trends & Drift**, `*-datalens-drift-report.json` | **Health → Trends & Drift → Data Changes**, `*-datalens-data-changes.csv`, `*-datalens-data-drift.json` |

Both run in the same command, so a daily job gets both.

![Schema drift: every finding with the rule that fired](images/schema-drift.png)

*Schema drift for the cricket demo, day 2 against day 1: 6 breaches, 9 warnings. A field disappeared, a type widened, coverage fell 30 points, a column was renamed.*

![Data drift: which rows changed, in which fields, before and after](images/data-drift.png)

*Data drift for the same two days: 271 of 665 matches changed (`city` blanked on 150, `attendance` filled on 153), and a new row appeared. Aggregate drift alone would only show the coverage move.*

## Why bother

- **Silent breakage is the expensive kind.** A renamed column or a half-empty feed doesn't fail the job that wrote it. It fails the dashboard, the model or the customer a day later.
- **Catch it at the door.** The check runs right after the load, so you can stop the pipeline (`--fail-on`) before bad data is published.
- **No threshold tuning for noisy feeds.** The rolling baseline learns each metric's normal range from recent runs, so a normal double-header day or month-end spike doesn't page anyone. See [scenario 05](../examples/scenarios/05-rolling-daily-baseline/README.md).
- **A contract, not just a guess.** Add an expected schema (`--schema`) and a field that goes missing or breaks a rule is a failure, not a trend. See [scenario 07](../examples/scenarios/07-byos-expected-schema/README.md).
- **Evidence, not an alarm.** Every finding names the field, the numbers before and after, and the rule that fired. Data changes come with a CSV you can hand to whoever owns the source.

## 1. The daily command

```bash
datalens analyze --cc nightly_export -o output \
  --version-tag "$(date +%F)" --run-date "$(date +%F)" \
  --compare-to rolling \
  --sample-size 0 \
  --fail-on fail --min-score health=70,dqi=85 --max-drop dqi=5 \
  --schema expected.schema.json \
  --notify "slack:$SLACK_WEBHOOK" --format json > datalens-summary.json
echo "exit code: $?"
```

| Flag | What it does |
|---|---|
| `--cc nightly_export` | Reads the source from a saved [connection](CONNECTION_CONFIG.md), so no secrets in the command. A file or folder works too: `-s file -p path`. |
| `--version-tag`, `--run-date` | Names the run and says which day's data it holds. History is ordered by `--run-date`, so a back-fill lands in the right place. |
| `--compare-to rolling` | Compares with the learned normal range of recent runs. `previous` compares with the last run; `baseline:<tag>` with a fixed run you trust. First day: it becomes the baseline. |
| `--sample-size 0` | Reads every row. **Data drift needs this**: it matches full rows, so a sampled object is skipped with a note. Schema drift works on samples too. |
| `--fail-on fail` | Non-zero exit when a breach is found. `--fail-on warn` is stricter. |
| `--min-score`, `--max-drop` | Gates on absolute scores (`health`, `dqi`, `completeness`…) and on how far a score may fall since the reference. |
| `--schema` | Checks your expected JSON Schema (required, type, enum, range, pattern). |
| `--notify` | Slack, a generic webhook, or a local file (see [section 3](#3-get-told-alerts)). Repeat it for several targets. |
| `--format json` | Prints a machine-readable summary on stdout. |

**Exit codes**, stable from 1.0: `0` ok · `1` warn (only with `--fail-on warn`) · `2` breach or failed gate · `3` error.

The JSON summary holds the scores, `drift.status`, `drift.highlights`, the expected-schema status, the top actions, `exit_code` and `gate_reasons`: enough to post a one-line message or open a ticket.

## 2. Run it daily in CI

The rolling baseline and the data diff both learn from **history** (`output/.history`), so the one thing the CI job must do is keep that folder between runs.

```yaml
# .github/workflows/data-quality.yml
name: data-quality
on:
  schedule: [{cron: "30 2 * * *"}]   # after your load finishes
  workflow_dispatch: {}
jobs:
  datalens:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v3
      - name: Restore history (the rolling baseline and data diff learn from it)
        uses: actions/cache@v4
        with:
          path: output/.history
          key: datalens-history-${{ github.run_id }}
          restore-keys: datalens-history-
      - name: Profile and gate
        run: |
          uv run --with datalens-ai datalens analyze --cc nightly_export -o output \
            --version-tag "$(date +%F)" --run-date "$(date +%F)" \
            --compare-to rolling --sample-size 0 --fail-on fail \
            --min-score health=70,dqi=85 --max-drop dqi=5 \
            --history-retention-days 90 \
            --notify "slack:${{ secrets.SLACK_WEBHOOK }}" --format json > datalens-summary.json
      - uses: actions/upload-artifact@v4
        if: always()
        with:
          name: datalens-report
          path: |
            output/**/*-datalens-report.html
            output/**/*-datalens-drift-report.json
            output/**/*-datalens-data-changes.csv
```

Notes:

- **A failed gate fails the job**, so the normal "workflow failed" email or notification also fires. `if: always()` still uploads the report.
- **Give the job read-only access** to the source (a read replica, a view, or an export folder), and keep credentials in repository secrets and `--cc` connections, never in the command line.
- **Other schedulers work the same way.** [`cron.sh`](../examples/scenarios/08-ci-gate/cron.sh) is the plain-cron version, and [`Jenkinsfile`](../examples/scenarios/08-ci-gate/Jenkinsfile) the Jenkins one (see [ephemeral agents](#ephemeral-agents-jenkins-on-ec2-autoscaled-runners)); Airflow, Jenkins, GitLab CI and Dagster only need the same command and a persistent history folder.
- **Treat the history folder as sensitive.** With data drift on it holds every row of each run, with detected-PII fields stored as keyed digests, and everything else as-is. A GitHub Actions cache is readable by anyone with read access to the repository, so for private or regulated data keep history on storage you control (a mounted volume, or an encrypted object store that you sync before and after the run) and pass it with `--history-dir`. Run `--no-data-diff` if you only want schema drift, in which case rows aren't stored. Details: [Usage → Data changes](USAGE.md#data-changes--same-rows-different-values).
- **Keep it small.** `--history-retention-days 90` prunes old runs. `drift.data_diff.max_rows` bounds what is kept per object.

### Ephemeral agents (Jenkins on EC2, autoscaled runners)

If the agent disappears after the build, there is nowhere to keep `output/.history`, and without it nothing is learned:
every run looks like the first. History must live **outside the agent**, restored before the run and saved after it.
Datalens only needs the folder to exist at the path you give with `--history-dir`. Baking history into the machine
image doesn't work, because the image is fixed and history changes daily.

| Where | How | Notes |
|---|---|---|
| **S3** (or any object store) | `aws s3 sync` down before the run and up after it | Simplest. Use an instance profile limited to one prefix and an encrypted bucket. |
| **Shared filesystem** (EFS, NFS) | Mount it on every agent and set `--history-dir` to it | No sync step. |
| **Build artifacts** | Archive the folder, restore it from the last successful build | No cloud setup, but breaks when build retention deletes that build. |

```bash
mkdir -p history && aws s3 sync s3://my-bucket/orders-feed/ history/ --only-show-errors   # restore (fail the build on error)
datalens analyze --cc nightly_export -o output --history-dir history \
  --version-tag "$(date +%F)" --run-date "$(date +%F)" --compare-to rolling --sample-size 0 --fail-on fail
status=$?
aws s3 sync history/ s3://my-bucket/orders-feed/ --delete --only-show-errors              # save, even if the gate failed
exit $status
```

- **Save even when the gate fails.** A breached run is kept out of the learned baseline automatically, so a bad day
  doesn't become "normal", but it still belongs in the timeline.
- **Never run two builds at once** against the same history (`disableConcurrentBuilds()` in Jenkins).
- **Fail the build if the restore fails.** An empty folder looks like a first run, and the learned range is lost.
- **Cold start.** The rolling baseline needs about 3 earlier runs; until then the fixed rules apply.
- **Size.** Schema and metrics are small (about 100 KB per run for the cricket demo). The stored rows for data drift are
  the bulk (about 1 MB per 100k rows). If you only need counts, coverage and schema drift, add `--no-data-diff`: no rows
  are stored, and the history stays small enough to sync in seconds.
- **Retention.** `--history-retention-days 90` prunes old runs on each run; the sync with `--delete` mirrors that.

A complete pipeline: [`Jenkinsfile`](../examples/scenarios/08-ci-gate/Jenkinsfile).

## 3. Get told: alerts

```bash
--notify "slack:https://hooks.slack.com/services/…"     # Slack incoming webhook
--notify "webhook:https://alerts.example.com/datalens"  # JSON POST of the run summary
--notify "file:alerts.jsonl"                            # one JSON line per run (local, testing)
```

A notification goes out per run with the status and the top highlights. To page only when it matters, combine it with `--fail-on fail`: warnings stay in the report, breaches stop the pipeline and alert.

Prefer your own routing? Run with `--format json` and read `exit_code`, `drift.status` and `gate_reasons`: forward to PagerDuty, Teams, email or a ticket tracker from a short script.

## 4. Decide what counts as a problem

Defaults are sensible; tune them where your data is different. All of this lives in the app config (`-c`), the connection config or `--drift-rules`. The most specific rule wins: **field → object → defaults → built-in**.

```yaml
drift:
  compare_to: rolling
  defaults:
    row_count: {drop_pct: 25}
    coverage:  {drop_pts: 10}
  objects:
    orders:
      row_count: {drop_pct: 10}        # orders should never shrink much
  data_diff:
    keys: {orders: order_id}           # or let it detect the identifier
    ignore_fields: [loaded_at]         # fields that always differ
    warn_changed_pct: 5                # % of matched rows changed
    fail_changed_pct: 25
```

- **Data changes are information by default.** Set `warn_changed_pct` / `fail_changed_pct` to make them gate: for a reference table that should barely move, 1% changed rows can already be a breach; for a daily-updated status column, it is normal.
- **Re-baselining.** After an intentional change (a rename, a new source), the old baseline will keep complaining. Run once with `--compare-to previous`, or save a new fixed baseline tag, so tomorrow starts from the new normal.
- **Backfills.** Pass the real `--run-date` of the data, not today's date, so the run lands in order.

Full rule syntax: [Usage → Drift rules](USAGE.md#drift-rules--thresholds-per-dataset-object-and-field).

## 5. When the alert fires

| You see | Likely cause | First thing to check |
|---|---|---|
| Row count outside its learned range | Truncated or duplicated load, missed partition | Source row counts for the day; the upstream job's log |
| Field removed or renamed | A producer changed their schema | The producer's release notes; the *renamed* finding names the likely new field |
| Type changed (`int` → `string`) | A new value shape such as `N/A` in a numeric column | The *Type Changes* card shows the share of the new type and examples |
| Coverage dropped | A column stopped being filled upstream | `Data Changes` shows whether rows were blanked (cleared) or just not added |
| Distribution shifted (PSI) | A segment disappeared, or a default value took over | The before/after percentages in the finding |
| Data Changes: many `cleared` | A join or lookup upstream stopped matching | The CSV: the keys and the fields, to send to the owner |
| Data Changes: many `changed` in one field | A rewrite, unit change or re-derivation | Sample a few rows from the CSV and ask the owner |
| Orphan rate rose | Child rows arrived before their parent | Relationships tab; the missing parent keys |

Then open the report's **Action Plan**: each finding becomes an action with the evidence, why it matters and a query to start with. `datalens serve <run folder>` lets you ask questions in plain English about the run.

## 6. A practical rollout

1. **Day 0.** Run once by hand against a good day. Read the report, then save an [expected schema](../examples/scenarios/07-byos-expected-schema/README.md) with `datalens schema infer` and edit it.
2. **Week 1.** Run daily with `--compare-to rolling` and no `--fail-on`. Read the findings, fix noisy ones with rules or `ignore_fields`.
3. **Week 2.** Turn on `--fail-on fail` and one notification target. Add gates (`--min-score`) for the scores you really depend on.
4. **Ongoing.** Add data-diff thresholds for the tables where a changed value is an incident. Review the timeline monthly to see whether health is trending down.

Related: [scenario 03: day-over-day drift](../examples/scenarios/03-day-over-day-drift/README.md) · [04: fixed baseline](../examples/scenarios/04-fixed-baseline/README.md) · [05: rolling baseline](../examples/scenarios/05-rolling-daily-baseline/README.md) · [08: CI gate and notifications](../examples/scenarios/08-ci-gate/README.md) · [12: history and re-scoring](../examples/scenarios/12-history-and-rescoring/README.md).

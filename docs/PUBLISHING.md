# Publishing to PyPI

How to release `datalens-ai` to [PyPI](https://pypi.org/project/datalens-ai/), so anyone can run
`pip install datalens-ai`. Releases go out from GitHub Actions with **Trusted Publishing**: PyPI trusts this
repository's workflow directly, so there is no API token to create, store or leak.

| | |
|---|---|
| Distribution name | `datalens-ai` (what people `pip install`) |
| Import name | `datalens` (what code imports) |
| Command | `datalens` |
| Version source | `__version__` in `src/datalens/__init__.py` (pyproject reads it) |
| Workflows | `.github/workflows/ci.yml` (every PR), `.github/workflows/publish.yml` (releases) |

The flow:

```
bump version + changelog ──► merge to main ──► push tag v1.0.1 ──► TestPyPI ──► check it installs
                                                                                     │
                                         PyPI ◄── publish GitHub Release v1.0.1 ◄────┘
```

---

## 1. Release checklist

Items marked **irreversible** can't be undone after upload.

### Package identity

- `datalens-ai` is the distribution name. PyPI treats `datalens-ai`, `datalens_ai` and `datalens.ai` as the same name.
- The import name is `datalens`. An unrelated package of the same import name exists on PyPI
  ([`datalens`](https://pypi.org/project/datalens/)), so don't install both in one environment. Renaming the import
  package later is a breaking change, so it stays `datalens`.
- `authors` is "Datalens Contributors", with no email. Anything added to package metadata is public in every release.

### Legal

- `LICENSE` is MIT, and `pyproject.toml` declares `license = "MIT"` (a PEP 639 SPDX expression, so there is no
  license classifier).
- **Demo data stays in the repo, not the package.** The Cricsheet data (ODC-BY 1.0) under `test_data/` is excluded
  from both the wheel and the sdist, so the package carries no third-party data. Keep it that way.
- All dependency licenses are permissive (BSD, MIT, Apache-2.0). Re-check when adding one.

### Contents (what ships)

- **Wheel:** only `src/datalens` (Python files plus `py.typed`). The report's CSS, JS and logos are embedded in
  Python modules, so no data files are needed.
- **sdist:** an explicit allow-list in `pyproject.toml` (`[tool.hatch.build.targets.sdist]`): `src/`, `tests/`,
  `README.md`, `LICENSE`, `CHANGELOG.md` and `pyproject.toml`. This keeps out `.datalens/`, `.claude/`, `output/`,
  `test_data/`, `docs/images/` and `examples/`. A file that must ship has to be added to that list.
- **Secrets:** run the scan in [section 6](#6-pre-release-secret-scan) before every release.

### README on PyPI

- PyPI shows `README.md` as the project page. **Relative links and images don't work there**, so the README uses
  absolute URLs: `https://raw.githubusercontent.com/m8d8/datalens.ai/main/...` for images and
  `https://github.com/m8d8/datalens.ai/blob/main/...` for links. Keep new links absolute.
- Images load from the `main` branch, so merge screenshots before releasing.
- `twine check --strict` must pass (CI runs it).

### Dependencies and Python versions

- `requires-python = ">=3.11"`. CI tests 3.11 to 3.14. Only list versions in `classifiers` that CI tests.
- `pandas` and `pymongo` are core dependencies, so every install gets them. This is deliberate: moving `pymongo`
  into an extra would break existing MongoDB users, and it would be a major-version change.
- Dependencies use lower bounds only (`>=`), as is normal for a library. Don't pin exact versions.
- `uv.lock` is committed, so CI installs the same versions every time. Refresh it with `uv lock --upgrade`.
- Optional extras: `ai`, `bigquery`, `cloud`, `alerts`, `metrics`, `all`, `dev`.

### Quality

- `uv run pytest` is green.
- `uv run ruff check src` is clean. CI enforces it. A few style rules that need manual refactors are listed under
  `ignore` in `pyproject.toml`; remove them from that list as the code is cleaned up.

### Irreversible

- **A version number can be uploaded only once.** Even after you delete it, PyPI never accepts it again. Try every
  release on TestPyPI first. To fix a bad release, publish the next patch version.
- **Prefer "yank" over "delete".** Yanking hides a broken release from `pip install` but keeps pinned installs
  working. Deleting breaks them, and still doesn't free the version number.

---

## 2. One-time setup

### 2.1 Accounts

1. Create accounts on [pypi.org](https://pypi.org/account/register/) and

   [test.pypi.org](https://test.pypi.org/account/register/). They're separate sites with separate accounts.
2. Turn on **two-factor authentication** on both (required for uploads). Save the recovery codes.

### 2.2 Register Trusted Publishers ("pending publishers")

The project doesn't exist on PyPI yet, so add a *pending* publisher. It creates the project on the first upload.

On **PyPI**: *Your account → Publishing → Add a new pending publisher → GitHub*:

| Field | Value |
|---|---|
| PyPI Project Name | `datalens-ai` |
| Owner | `m8d8` |
| Repository name | `datalens.ai` |
| Workflow name | `publish.yml` |
| Environment name | `pypi` |

Do the same on **TestPyPI** with environment name `testpypi`.

These values must match `.github/workflows/publish.yml` exactly, or the upload fails with
`invalid-publisher`.

### 2.3 GitHub environments

In the repo: *Settings → Environments → New environment*.

1. Create `testpypi`.
2. Create `pypi`. Under **Deployment protection rules**, add yourself as a **required reviewer**. Then every

   PyPI release waits for your click, even if someone else publishes a GitHub Release.
3. *Optional:* under each environment's **Deployment branches and tags**, allow only tags matching `v`*.

Also check *Settings → Actions → General → Workflow permissions* is left at **read** (the default). The publish
jobs ask for `id-token: write` themselves.

### 2.4 Protect the release path

- *Settings → Branches*: protect `main` (require PRs and the **CI** check).
- *Settings → Rules → Tags* (optional): only maintainers can create `v`* tags.

---

## 3. Every release

### 3.1 Prepare (on a branch)

1. **Pick the version** using [SemVer](https://semver.org/): `MAJOR.MINOR.PATCH`.
   - **PATCH** (1.0.1): bug fixes only.
   - **MINOR** (1.1.0): new features, flags or report sections; nothing existing breaks.
   - **MAJOR** (2.0.0): anything that breaks the public contract (see [section 7](#7-what-counts-as-a-breaking-change)).
2. **Bump it in one place**, `src/datalens/__init__.py`:
   ```python
    __version__ = "1.0.1"
   ```
3. **Update** `CHANGELOG.md`**.** Move items from *Unreleased* into a new `## [1.0.1] - YYYY-MM-DD` section, and

   update the compare links at the bottom.
4. **Build and check locally:**
   ```bash
    rm -rf dist
    uv build                                   # dist/datalens_ai-1.0.1.tar.gz + .whl
    uvx twine check --strict dist/*
    tar tzf dist/*.tar.gz | cut -d/ -f2 | sort -u   # only src, tests, README, LICENSE, CHANGELOG, pyproject
   ```
5. **Smoke-test the wheel in a clean environment:**
   ```bash
    uv venv /tmp/dl-smoke && uv pip install --python /tmp/dl-smoke/bin/python dist/*.whl
    /tmp/dl-smoke/bin/datalens version
    /tmp/dl-smoke/bin/datalens analyze -s file -p test_data/cricket/day1 --pattern "*.jsonl.gz" -o /tmp/dl-out
   ```
6. Run the [secret scan](#6-pre-release-secret-scan).
7. Open a PR, wait for **CI** to pass, and merge to `main`.

### 3.2 Publish to TestPyPI

```bash
git checkout main && git pull
git tag -a v1.0.1 -m "datalens-ai 1.0.1"
git push origin v1.0.1
```

The **Publish** workflow then:

1. checks the tag matches `__version__` (it fails if `v1.0.1` ≠ `1.0.1`);
2. runs the tests, then builds and checks the package;
3. uploads to TestPyPI.

Then check that it installs from TestPyPI. Dependencies come from real PyPI, hence the extra index:

```bash
uv venv /tmp/dl-test && source /tmp/dl-test/bin/activate
pip install -i https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ "datalens-ai[ai]==1.0.1"
datalens version && datalens --help
deactivate
```

Look at the project page on https://test.pypi.org/project/datalens-ai/ : README, images, links and metadata.

### 3.3 Publish to PyPI

1. On GitHub: *Releases → Draft a new release*, choose tag `v1.0.1`, title `v1.0.1`, and paste the changelog

   section as the notes.
2. Click **Publish release**.
3. The **Publish** workflow rebuilds from the tag and waits for approval on the `pypi` environment. Approve it.
4. Check that it worked:
   ```bash
    pip install --no-cache-dir "datalens-ai==1.0.1" && datalens version
   ```

    Then check https://pypi.org/project/datalens-ai/.

### 3.4 After the release

- Add a fresh `## [Unreleased]` section to `CHANGELOG.md` if it isn't there.
- The PyPI badge in the README updates on its own.
- If something is broken: **yank** the release (*PyPI → Manage → Releases → Options → Yank*), fix it, and
release the next patch version.

---

## 4. Manual fallback (no GitHub Actions)

Use this only if Actions is unavailable. It needs an API token.

1. On PyPI: *Account settings → API tokens → Add API token*, scoped to **project: datalens-ai** (after the

   first upload; until then, use an account-wide token and delete it straight after).
2. Upload:
   ```bash
    uv build
    uvx twine check --strict dist/*
    UV_PUBLISH_TOKEN=pypi-... uv publish --publish-url https://test.pypi.org/legacy/   # TestPyPI first
    UV_PUBLISH_TOKEN=pypi-... uv publish                                            # then PyPI
   ```
3. Never commit the token, and never put it in `secrets.yaml`, `.env` or the shell history. Revoke it when done.

---

## 5. Troubleshooting

| Problem | Cause and fix |
|---|---|
| `invalid-publisher` | The trusted publisher's owner, repo, workflow file or environment name doesn't match. Compare step 2.2 with `publish.yml`. |
| `File already exists` | That version was uploaded before (perhaps then deleted). Bump the version. |
| `Tag matches package version` step fails | The tag and `__version__` differ. Delete the tag (`git push --delete origin v1.0.1`), fix it, and tag again. |
| Images broken on PyPI | A relative link crept into the README, or the image isn't on `main` yet. |
| `The description failed to render` | Run `uvx twine check --strict dist/*` locally and fix the Markdown. |
| `pip install` from TestPyPI can't find `pandas` | Add `--extra-index-url https://pypi.org/simple/`. |
| Wrong files in the sdist | Edit the allow-list in `[tool.hatch.build.targets.sdist]`. Patterns start with `/`, so they match only at the repo root. |

---

## 6. Pre-release secret scan

The wheel ships only `src/` and the sdist ships only the allow-listed files, so a leak can only come from
those. A quick check:

```bash
# token shapes: Anthropic, OpenAI, GitHub, AWS, Google, Slack, private keys
git ls-files src tests README.md CHANGELOG.md pyproject.toml | xargs grep -n -I -E \
  'sk-ant-[A-Za-z0-9_-]{20,}|sk-(proj-)?[A-Za-z0-9]{32,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|xox[baprs]-|hooks\.slack\.com/services/T|BEGIN [A-Z ]*PRIVATE KEY' \
  && echo "REVIEW THE LINES ABOVE" || echo "clean"

# local paths or personal details
git ls-files src tests README.md | xargs grep -n -I -E '/Users/|/home/[a-z]' || echo "clean"
```

For a deeper scan, including git history, use [gitleaks](https://github.com/gitleaks/gitleaks):
`gitleaks detect --source . --log-opts="--all"`.

---

## 7. What counts as a breaking change

From 1.0.0 these are the public contract. Changing them incompatibly needs a new **major** version:

- **CLI:** command names, flag names and their meaning, and default behaviour.
- **Exit codes:** 0 ok, 1 warn, 2 fail, 3 error.
- **Config files:** app config (`-c`), connection configs (`--cc`), `secrets.yaml` keys, the `drift:` rules
format and `x-datalens` blocks in expected schemas.
- **Machine-readable output:** `*-run-summary.json`, `*-drift-report.json`, `--format json` output, and the
output file names that CI scripts read.
- **Python API:** `datalens.analyze()` and the fields of its result that the README documents.

Not part of the contract, so they can change in a minor release: the HTML report's layout and styling, score
wording, AI prompt text, and anything in a module whose name starts with `_`.

Adding things (new flags, new JSON fields, new tabs) is always a minor release. Deprecate before removing: keep
the old flag working with a warning for at least one minor release.

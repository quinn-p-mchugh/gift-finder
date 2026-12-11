# Contributing and repairs

New here? Read the [README](README.md) for what gift-finder does, then [ARCHITECTURE.md](ARCHITECTURE.md) for the modules and a run step by step.

## Setup

Python 3.11 or newer. In the project folder:

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt    # the exact versions CI uses, with hashes
pip install --no-deps -e .         # gift-finder itself, editable
python -m playwright install chromium
```

## When a find is missing or wrong

Most problems come from a site that words things in a way the rules do not know yet. Fix them in the rule files when you can; code changes are for new kinds of pages.

1. **Reproduce it** with only that link, so the log is short:

   ```bash
   gift-finder "https://example.org/support" --out /tmp/gf --verbose
   ```

   `run.log` lists every page opened and why it was picked. Open `/tmp/gf/report.html` to see the finds.

2. **Find the step that missed it.**

   - **The page with the offer was never opened.** Check the log for its address. If it is missing, the link to it did not look promising: see `follow_priority` in `gift_finder/crawler.py`, which scores a link from its text and path. To try one:

     ```bash
     python -c "from gift_finder.crawler import follow_priority; print(follow_priority('https://a.org/gift-shop', 'Gift shop'))"
     ```

     `None` means never followed; 0 is followed first, 3 last.
   - **The page was opened but nothing was found.** Try the page's own words against the phrase rules. Link, button and heading texts go in the list of pairs:

     ```bash
     python -c "from gift_finder import detect; print(detect.signals_from_text('https://a.org/', 'Give a gift membership', [('Gift a membership', '/gift')]))"
     ```

   - **Something was found that is not an offer.** The find's `how_found` column says which detector made it (page text, link, structured data, store catalogue). Most false finds are a common word in body text: the fix is `links_only = true` on that phrase.

3. **Fix it** in the file the table below names, or in code for anything else. Rule changes also clean results saved earlier: the reports re-check phrase finds against the current rules (`gift_finder/tidy.py`), so `gift-finder SAME-INPUT --report-only` shows the effect without crawling again.

4. **Pin the fix with a test** in `tests/test_units.py`, built from what the real page contains (a link text, a snippet of HTML). Say in the test's docstring which site it came from.

5. **Check the golden file.** `tests/golden/finds.json` holds every find from the end-to-end test's fixture sites. If your change should alter it, refresh it and read the diff before committing:

   ```bash
   UPDATE_GOLDEN=1 python -m pytest -q tests/test_integration.py -k golden
   git diff tests/golden/
   ```

   A diff you did not expect is a bug, not a new expectation.

## Fixing a find without code

The rules are TOML files in `gift_finder/rules/`. Each one explains its fields at the top.

| Symptom | File | Fix |
|---|---|---|
| A link to a support platform (a new tip jar, a fundraiser) is not reported | `rules/platforms.toml` | Add a `[[platform]]` with its host as `match` |
| A platform has the wrong kind, or is not marked giftable | `rules/platforms.toml` | Change its `kind` or `giftable` |
| Wording that offers something ("Give a membership") is not found | `rules/phrases.toml` | Add a `[[phrase]]`, with `links_only = true` if the words also appear in articles |
| A common word in an article ("workshops") is reported as a find | `rules/phrases.toml` | Set `links_only = true` on that phrase, or narrow its `pattern` |
| A page with offers on it is never opened | `rules/crawl.toml` | Add its link word to `follow_strong` or `follow_weak`, or its path to `probe_paths` |
| Pages that never have offers (careers, press) use up the page budget | `rules/crawl.toml` | Add the path to `skip_path` or the link text to `skip_link_text` |
| A store platform is reported on a site that sells nothing | `rules/crawl.toml` | Narrow `store_evidence` |
| A link to a platform's own page (its terms, sign-up or home page) is reported | `rules/crawl.toml` | Add the path to `platform_site_pages` |
| A Shopify product is filed as a physical item but is a course, book or ticket | `rules/crawl.toml` | Add its product type's word to the right list in `[shopify_types]` |
| Any product is filed as a physical item but is a membership, book, template or other kind | `rules/crawl.toml` | Add a `[[product_kind]]` with a `name`, `link` or `host` pattern (and `unless` for merch it must skip) |
| A product is in the wrong group of **What it is** (its kind is right) | `rules/categories.toml` | Add a `[[product]]` whose `pattern` matches its name and whose `category` is a full path from `gift_finder/data/shopify_categories.txt`. Add the product to `tests/category_examples.toml` |
| A donation, membership or other find is in the wrong group | `rules/categories.toml` | Change or add a `[[group]]`; the first match for a kind wins |
| A discount ("Save $20", "$10 off") is shown as the price | `rules/crawl.toml` | Add the word to `discount_before` or `discount_after` |
| Different people's pages on one host share one row | `rules/hosts.toml` | Add the host to `multi_tenant`; its saved links are then grouped by owner (`owners.py`) |
| One owner's pages on a shared host are split by another spelling of their page (`/c/ana` and `/ana`) | `rules/hosts.toml` | Add an `[[owner_alias]]` with the host and the prefix to `strip` |
| Two unrelated subdomains (`ana.example.com`, `bo.example.com`) are treated as one site | `rules/hosts.toml` | Add `example.com` to `shared_suffixes` |
| A short link is not followed to where it leads | `rules/hosts.toml` | Add the host to `shorteners` |
| A link-in-bio page is not opened | `rules/hosts.toml` | Add the host to `link_hubs` |
| A site's own terms forbid bots | `rules/hosts.toml` | Ask the maintainer first. Add a `[[no_crawl]]` only with `terms_url` linking the clause |

Kinds are `gift`, `membership`, `digital`, `course`, `event`, `shop`, `book`, `tip`, `donation`, `sponsor`, `crowdfund`, `newsletter` and `service`. Patterns are [Python regular expressions](https://docs.python.org/3/library/re.html#regular-expression-syntax), matched without regard to case. In TOML, single-quoted strings keep backslashes as they are, so write patterns as `'\bgift\b'`.

Users can add rules of their own without changing the package: `--rules my-rules.toml` takes a file in this same format (see the README's "Your own rules"). It is a good way to try a rule before proposing it here.

## Before a pull request

```bash
ruff check . && ruff format --check . && pydoclint gift_finder && mypy && python -m pytest -q && pip-audit -r requirements.txt --require-hashes --disable-pip
```

CI runs the same checks on Python 3.11 and 3.13, every Monday as well as on each push, since new vulnerabilities appear without a commit. It also runs the tests under [coverage.py](https://coverage.readthedocs.io/) to list the lines and branches no test runs. To see that list locally:

```bash
coverage run -m pytest -q && coverage report
```

There is no minimum: use the list to find untested code worth a test, not to chase a number.

## Code style

- **Every function, method, and class has a Google-style docstring**, private and nested ones included: a one-line summary, then `Args:`, `Returns:` and, where it raises, `Raises:`. `ruff` checks public names, `pydoclint` checks that the sections match the signature, and `tests/test_docstrings.py` fails on any function or class without one.
- **Module-level constants** get a docstring string on the line after them, saying what the value is for. `tests/test_docstrings.py` checks this too (each module's `LOG` is exempt).
- **Each function does one thing.** `ruff` fails a function with more than 25 statements, 6 arguments, or a complexity above 8. When one grows past that, split it at a natural seam (one step, one kind of page) rather than raising the limit.
- **No duplicated logic.** `report.html` and `gift_finds.db` are built from the same rows (`report.find_rows`); the built-in rule files and a user's `--rules` file are read by the same builders in `config.py`.
- **No em dashes** in code, docs, rules, or anything the report shows. `tests/test_style.py` checks.
- **The report page's script and styles** live in `gift_finder/static/` and are copied into `report.html` when it is written, so the page works offline. So are the two libraries it uses, [itemsjs](https://github.com/itemsapi/itemsjs) (filters and search) and [Floating UI](https://floating-ui.com/) (placing the filter explanations), from `static/vendor/`.

## Upgrading dependencies

Dependencies are listed once, in `pyproject.toml`: what gift-finder needs under `[project] dependencies`, Datasette under the optional `browse` extra, and tools for checks and tests under `[dependency-groups] dev`. `requirements.txt` is generated from it. It pins every package, including the ones those depend on, with hashes, so checks do not change between runs and a tampered download is refused ([pip: repeatable installs](https://pip.pypa.io/en/stable/topics/repeatable-installs/)). Do not edit it by hand.

To add, remove, or upgrade a dependency, edit `pyproject.toml`, then regenerate the lock file with [uv](https://docs.astral.sh/uv/) (`pip install uv`):

```bash
uv pip compile pyproject.toml --group dev --generate-hashes --universal --python-version 3.11 -o requirements.txt
```

To upgrade everything the pins allow, add `--upgrade`. After upgrading Playwright, run `python -m playwright install chromium` for its matching browser. Then run the tests and read the golden-file diff: a new browser can render pages differently.

The vendored JavaScript libraries are upgraded by hand too: `gift_finder/static/vendor/README.md` lists their versions and checksums and says how. A test fails if a file no longer matches its checksum.

The embedding model is pinned to a commit of its Hugging Face repository (`[model]` in `rules/categories.toml`). To upgrade it, change `revision`, run `pytest tests/test_categories.py`, and compare the score. Shopify's taxonomy (`gift_finder/data/shopify_categories.txt`) is updated by a monthly workflow, `.github/workflows/taxonomy.yml`, which opens a pull request; it needs "Allow GitHub Actions to create and approve pull requests" turned on in the repository's Actions settings.

GitHub Actions in `.github/workflows/` are pinned to a full commit, with the version in a comment. Dependabot opens a pull request each month when one has a new release.

## Releasing

1. Set `__version__` in `gift_finder/__init__.py`.
2. Rename "(unreleased)" in `CHANGELOG.md` to the date.
3. Tag the commit `vX.Y.Z`.

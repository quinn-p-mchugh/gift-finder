# AGENTS.md

Instructions for AI coding agents working on gift-finder. People should start with the [README](README.md). This file covers what an agent needs and links to the human docs rather than repeating them, as the [AGENTS.md format](https://agents.md/) suggests. Its layout follows GitHub's [lessons from over 2,500 AGENTS.md files](https://github.blog/ai-and-ml/github-copilot/how-to-write-a-great-agents-md-lessons-from-over-2500-repositories/): commands first, then structure, style, and boundaries.

Adapted from the AGENTS.md of [cny-business-watch](https://github.com/quinn-p-mchugh/cny-business-watch), by the same maintainer. Each rule either links its source or is marked **house rule**: a decision the maintainer made.

## Commands

```bash
pip install -r requirements.txt && pip install --no-deps -e .   # exact tool versions, then the package
python -m playwright install chromium                           # the browser the crawler drives
gift-finder links.txt --limit 20 --out /tmp/gf                  # a small real run
```

Full setup, including a virtual environment, is in [CONTRIBUTING.md](CONTRIBUTING.md#setup).

While iterating, run only the tests for what you changed, as [temporalio/sdk-python](https://github.com/temporalio/sdk-python/blob/main/AGENTS.md) and [pydantic/pydantic-ai](https://github.com/pydantic/pydantic-ai/blob/main/AGENTS.md) advise. For example:

```bash
python3 -m pytest -q tests/test_units.py -k jsonld
```

Then run every check CI runs before saying a change is done:

```bash
ruff check . && ruff format --check . && pydoclint gift_finder && mypy && python -m pytest -q && pip-audit -r requirements.txt --require-hashes --disable-pip
```

If a change alters what is found, the golden-file test fails. Refresh it only when the change is intended, and read the diff (CONTRIBUTING.md, "When a find is missing or wrong").

## Where things are

- `gift_finder/`: the package, one module per job. `cli.py` runs a crawl; `plan.py` decides what to crawl; `crawler.py` crawls one row; `detect.py` reads a page for gift and support options; `report.py` and `browse_page.py` write `gift_finds.db` and `report.html`.
- `gift_finder/categories.py`, `rules/categories.toml`, `data/shopify_categories.txt`: the groups under each kind in the **What it is** filter (Shopify's product taxonomy for products, via rules and then a model2vec model).
- `gift_finder/rules/*.toml`: the platforms, phrases, host lists, and crawl words the detectors use. Prefer a rule change to a code change; CONTRIBUTING.md has a symptom, file, fix table. `config.py` loads them.
- `gift_finder/static/`: the script and styles copied into `report.html`; `static/vendor/` holds itemsjs and Floating UI, upgraded by hand (see its README).
- `gift_finder/tidy.py`, `titles.py`, `prices.py`, `rates.py`: clean-up, names, prices and exchange rates, applied when reports are written, so `--report-only` improves old results.
- `tests/test_units.py`, `tests/test_sources.py`: fast tests with no network. `tests/test_integration.py`: real Chromium against local fixture sites, checked against `tests/golden/finds.json`. `tests/test_stop.py`: Ctrl+C on a real process. `tests/test_docstrings.py`, `tests/test_style.py`: docstrings and no em dashes.
- [ARCHITECTURE.md](ARCHITECTURE.md): the modules, data types, and a run step by step.
- `gift_finds/` (or `--out`): written by a run. Do not edit by hand; rebuild with `--report-only`.

## Boundaries

**Always**
- Run the checks above, and show their output.
- Fix plain errors within the task without asking. Bring judgment calls to the maintainer.
- Read the full diff after a merge, a conflict, or a scripted edit.
- For a detection change, pin it with a test built from what the real page contains (a link text, a snippet of HTML), and say which site it came from.
- Update README.md in the same change when behavior changes, and add a line to CHANGELOG.md.

**Ask the maintainer first**
- Any change to what users see: report layout, labels, filters, column names, or the order of results. Give the reason and the evidence with the proposal.
- A new dependency or tool.
- Adding a site to the list of sites that are never crawled (`NO_CRAWL_RULES`). Only a site whose own terms forbid bots qualifies; link the clause. **House rule.**
- Changing a test's expectation beyond what the task asked for.
- Merging to `main`.

**Never**
- Commit secrets, including a Raindrop API token. "Never commit secrets" was the most common helpful rule in GitHub's study.
- Commit personal data: saved links, bookmark exports, or the results of a real run (`results.jsonl`, `gift_finds/`). They show what someone reads and buys. Copy only the snippet of a public page a test needs, and use made-up links otherwise. **House rule.**
- Crawl a page robots.txt disallows, or a site whose terms forbid bots. **House rule.**
- Rank results. More finds do not make a better gift; users browse with filters. **House rule.**
- Load anything in `report.html` from the network. It must work offline; libraries are vendored. **House rule.**
- Skip, disable, or loosen a test to get a green run.

## How to work with the maintainer

These come from mistakes made earlier in the maintainer's projects. **House rules.**

- **Do the main goal first.** Before finishing, reread the original request and check the result against it.
- **Confirm words with two meanings before building.** "Issue", "report", and "browse" can each mean two things. If the risk is small, say which meaning you used and continue.
- **Answer every question asked.** Before moving on, check that each question in the maintainer's message has an answer. Do not fold an answer into the end of a long reply.
- **When asked for the best approach, recommend one.** Give the recommendation, the sources, and what it costs. Do not hand back a menu of options.
- **Give context for every proposal.** Say what problem it solves and how you know, so the maintainer can decide without asking.
- **Push back** when a request has a weakness, with the reason and a source, then do what the maintainer decides.
- **Say what you removed and why,** including copy, files, and features.
- **Look for what exists before building.** Search this repository, then maintained libraries, then published standards. Build from scratch only after saying why those do not fit.
- **Do the smallest change that solves the problem.** Avoid unrelated cleanups in a behavior change. Add a dependency only if it clearly pays for itself and is actively maintained (see the [OpenSSF Scorecard "Maintained" check](https://github.com/ossf/scorecard/blob/main/docs/checks.md)).
- **Verify claims at the primary source.** Link it, and say when you are unsure. Before saying something does not exist, check the official docs or source code, and say where you looked.
- **Show evidence, not claims.** Report the command you ran and its output, or a screenshot ([Claude Code best practices](https://code.claude.com/docs/en/best-practices)). Open `report.html` in a browser and click a filter before saying the page works. For a detection change, run it on real sites and read the finds, not just the test results.

## What makes the results useful

- **Browsing, not ranking.** Every find can be filtered (kind, price band, giftable, physical, folder, site, how found) and searched; nothing is scored. **House rule.**
- **Every saved link is accounted for.** A link that was not crawled says why in `saved_links.status`. **House rule.**
- **Precision over volume.** A common word in article text ("workshops", "gift cards") is not a find; it counts only on a link, button, or heading. Past events, sold-out items, free items, and product variants are left out. **House rule.**
- **One source for every number.** `report.html` and `gift_finds.db` are built from the same rows (`report.find_rows`), so they never disagree. Kent Beck's design rules include "no duplicated logic" ([Martin Fowler](https://martinfowler.com/bliki/BeckDesignRules.html)).
- **Build for everyone.** Groups, filters, and rules must suit anyone's saved links, not only the maintainer's. Take group names from a published standard, and put one person's preference in a setting. **House rule.**
- **Never lose a long run.** A crawl can take hours. Save results as they arrive, and make sure a failure while writing reports can be recovered with `--report-only`. Every message must be true. **House rule.**
- **Be a good visitor.** Follow robots.txt, one site per domain at a time, a delay between pages, and never load the same page twice in a run. **House rule.**

## Writing that gets published

This covers the README, the report, labels, and messages the CLI prints.

- **Start from what the reader needs. House rule.** Treat the maintainer's notes as background, not as copy to repeat.
- **Use plain words, in code comments too. House rule.** Explain a term before relying on it. Show times in minutes, hours, and days.
- **Publish only claims you have checked. House rule.**
- **Labels say exactly what they mean.** Headings and labels describe their topic or purpose ([WCAG 2.4.6](https://www.w3.org/WAI/WCAG21/Understanding/headings-and-labels.html)).
- **Link text names the destination** ([WCAG 2.4.4](https://www.w3.org/WAI/WCAG21/Understanding/link-purpose-in-context.html)). A find's title links to the find.
- **One idea per sentence.** Use headings so readers can scan ([digital.gov](https://digital.gov/guides/plain-language/writing/clear-short)).
- **Be consistent.** The same thing looks the same everywhere ([NN/g, consistency and standards](https://www.nngroup.com/articles/consistency-and-standards/)).
- **Never use color or an emoji alone to carry meaning** ([WCAG 1.4.1](https://www.w3.org/WAI/WCAG21/Understanding/use-of-color.html)).
- **Use the serial (Oxford) comma:** "kind, price, and folder" ([APA Style](https://apastyle.apa.org/style-grammar-guidelines/punctuation/serial-comma)).
- **No em dashes. House rule.**
- **Dates:** write dates in full in text ("October 1, 2026"); compact places such as cards may use short months ("Oct 1, 2026") ([GOV.UK A to Z](https://guidance.publishing.service.gov.uk/writing-to-gov-uk-standards/style-guides/a-to-z-style-guide/)).

## Code

- **Docstrings follow the [Google Python Style Guide, section 3.8](https://google.github.io/styleguide/pyguide.html#38-comments-and-docstrings):**
  - a summary line, then `Args:`, `Returns:` (or `Yields:`), and `Raises:` where they apply;
  - every function and class has one, private and nested ones included;
  - every module constant has one, on the line after it.
- **Prefer small, focused functions** ([Google Python Style Guide, 3.18](https://google.github.io/styleguide/pyguide.html#318-function-length)). `ruff` enforces at most 25 statements, 6 arguments, and complexity 8. Split at a natural seam; never raise the limits.
- **Fix the cause, then apply the fix everywhere it belongs. House rule.** Change the shared rule or function, not one copy of it.
- **Match the method to the number of cases. House rule.** A few exceptions go in a short list in `rules/*.toml`. When exceptions keep growing, look for a general method, as the category model does.
- **No duplicated logic** ([Beck's design rules](https://martinfowler.com/bliki/BeckDesignRules.html)). Before writing a helper, search `gift_finder/` for one that already does the job.
- **Pin a fix with a test** built from the real page that showed the problem. It must fail before the fix and pass after it.

## Sources

For people and agents checking where a rule comes from.

**Writing AGENTS.md**
- [AGENTS.md format](https://agents.md/)
- [GitHub: how to write a great AGENTS.md, lessons from over 2,500 repositories](https://github.blog/ai-and-ml/github-copilot/how-to-write-a-great-agents-md-lessons-from-over-2500-repositories/)
- [Claude Code docs: CLAUDE.md and AGENTS.md](https://code.claude.com/docs/en/memory)
- [Claude Code best practices](https://code.claude.com/docs/en/best-practices)

**Example AGENTS.md files from Python projects**
- [pydantic/pydantic-ai](https://github.com/pydantic/pydantic-ai/blob/main/AGENTS.md)
- [temporalio/sdk-python](https://github.com/temporalio/sdk-python/blob/main/AGENTS.md)

**Content, accessibility, and code**
- [NN/g: consistency and standards](https://www.nngroup.com/articles/consistency-and-standards/)
- [digital.gov: clear, short writing](https://digital.gov/guides/plain-language/writing/clear-short)
- [APA Style: serial comma](https://apastyle.apa.org/style-grammar-guidelines/punctuation/serial-comma)
- [GOV.UK A to Z style guide (dates)](https://guidance.publishing.service.gov.uk/writing-to-gov-uk-standards/style-guides/a-to-z-style-guide/)
- [WCAG 2.1, 1.4.1 Use of color](https://www.w3.org/WAI/WCAG21/Understanding/use-of-color.html)
- [WCAG 2.1, 2.4.4 Link purpose](https://www.w3.org/WAI/WCAG21/Understanding/link-purpose-in-context.html)
- [WCAG 2.1, 2.4.6 Headings and labels](https://www.w3.org/WAI/WCAG21/Understanding/headings-and-labels.html)
- [Google Python Style Guide, 3.8 Comments and docstrings](https://google.github.io/styleguide/pyguide.html#38-comments-and-docstrings)
- [Google Python Style Guide, 3.18 Function length](https://google.github.io/styleguide/pyguide.html#318-function-length)
- [Martin Fowler: Beck design rules](https://martinfowler.com/bliki/BeckDesignRules.html)
- [OpenSSF Scorecard checks ("Maintained")](https://github.com/ossf/scorecard/blob/main/docs/checks.md)

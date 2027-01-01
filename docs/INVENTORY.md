# The app inventory: build it, curate it, keep it measured

`app_inventory/<app>.json` is the map Agents 2 and 3 use to write and review
code: every page, and for each element worth automating a selector that has
been **measured against the live page**, not guessed from the DOM. Four
app-agnostic CLIs build and maintain it (all need `playwright install
chromium`). This is the one place the inventory, its tooling and its JSON are
documented; GUIDE.md and REUSE_FOR_NEW_PROJECT.md point here.

> **The inventory is the ONLY app knowledge Agents 2 and 3 receive.**
> `prompts/app_context/*.md` goes to Agent 1 alone. So anything the code
> generator must know belongs in `elements_notes` here — writing it only in the
> markdown sends it to the wrong agent.

The tools are standalone. Nothing in them names an application; the only file
you edit is `config/config.yaml`.

---

## Setup

```powershell
pip install --require-hashes -r requirements.lock
playwright install chromium
```

Edit **`config/config.yaml`** — three lines matter:

```yaml
app_under_test:
  name: "Your Application"
  base_url: "https://your-app.example"     # no trailing slash
  inventory_file: "app_inventory/app.json"
```

Credentials go in the environment, never on the command line, where they end up
in shell history and CI logs:

```powershell
$env:INVENTORY_USER = "someone@example.com"
$env:INVENTORY_PASS = "..."
```

Both tools are app-neutral. `--test-attrs` selects the test-id attribute your app
uses (the default set covers `data-test`, `data-testid`, `data-cy` and more), and
login fields auto-detect by input type — override with `--login-url`,
`--username-selector`, `--password-selector`, `--submit-selector`, or skip login
entirely with `--no-login`.

---

## The sequence, end to end

```
  1. generate_inventory          crawl the live app         -> one draft per auth state
  2. promote_draft               merge + strip embeds       -> one clean draft
  3. verify_locators             measure every selector     -> what does not resolve
  4. CURATE BY HAND              notes, families, meaning   -> a real inventory
     (verify_locators again on the curated file)
  5. check_inventory_staleness   the nightly check (Inventory Health)
```

Steps 1–3 are mechanical. **Step 4 is the one that matters** and the only one
that cannot be automated, and it takes the most time: a crawler records what a
page **contains**; only a person knows what it **means**.

---

# 1 · Crawl — `generate_inventory`

| Flag | Default | |
|---|---|---|
| `--urls` | — | comma-separated paths, joined onto `base_url` |
| `--crawl` | off | follow same-origin links instead of a fixed list |
| `--max-pages` | `20` | stop after this many pages |
| `--max-depth` | `2` | how many link-hops from the start |
| `--test-attrs` | from config | attributes to treat as first-class hooks |
| `--login-url` | — | path to the sign-in form |
| `--username-selector` `--password-selector` `--submit-selector` | auto | override when the form is unusual |
| `--username` / `--password` | env | prefer `INVENTORY_USER` / `INVENTORY_PASS` |
| `--no-login` | off | skip sign-in entirely |
| `--headed` | off | **watch the crawl happen** |
| `--output` | `app_inventory/generated.draft.json` | where the draft lands |

`--urls` and `--crawl` combine: the URLs become starting points, and `--crawl`
follows links from each. `--login-url` says where to SIGN IN; it does not add
that page to the crawl.

Every selector is measured against the page it came from before it is written,
so a locator that resolves to zero is reported at crawl time rather than
discovered days later.

## Combinations worth knowing

**A named list** — what to use once you know the app.

```powershell
python -m scripts.generate_inventory --no-login `
  --urls "/,/search,/item/1" --output app_inventory/public.draft.json
```

**Explore an unfamiliar app.**

```powershell
python -m scripts.generate_inventory --no-login --crawl `
  --max-pages 15 --max-depth 2 --output app_inventory/survey.draft.json
```

**Shallow and wide** — the main sections, without wandering into pagination.

```powershell
python -m scripts.generate_inventory --no-login --crawl `
  --max-depth 1 --max-pages 40 --output app_inventory/top-level.draft.json
```

**Narrow and deep** — follow one area a long way down.

```powershell
python -m scripts.generate_inventory --crawl --urls "/admin" `
  --max-depth 4 --max-pages 10 --login-url /login `
  --output app_inventory/admin.draft.json
```

**Watch it work.** The most useful flag when something is wrong: you see the
sign-in happen, the pages load, and any redirect or ad interstitial.

```powershell
python -m scripts.generate_inventory --headed --login-url /login `
  --urls "/dashboard" --output app_inventory/debug.draft.json
```

## Choosing max-pages and max-depth

`--max-depth 1` is the site's main navigation. `2` reaches most of a small app.
`3` and beyond usually finds pagination and detail pages that are all the same
shape — many pages that add nothing. Start at `--max-depth 1 --max-pages 10`
and widen only if pages you expected are missing.

## Crawl one authentication state at a time

A single crawl cannot be both signed in and signed out, and the two see
different pages: a sign-in page does not exist for an authenticated visitor,
and the navigation changes once a session exists. One run per auth state.

```powershell
# signed out - including the sign-in page, which you cannot be signed in to see
python -m scripts.generate_inventory --no-login `
  --urls "/,/login" --output app_inventory/public.draft.json

# signed in
python -m scripts.generate_inventory `
  --login-url /login `
  --username-selector "input[name='username']" `
  --password-selector "input[name='password']" `
  --submit-selector "button[type='submit']" `
  --urls "/dashboard,/account,/cart" `
  --output app_inventory/auth.draft.json
```

The same on bash:

```bash
# signed OUT — the only state in which a login/signup form exists
python -m scripts.generate_inventory --no-login \
  --urls "/login" --output app_inventory/login.draft.json

# signed IN — everything else
python -m scripts.generate_inventory --login-url /login \
  --urls "/,/products,/cart,/records/1" \
  --output app_inventory/main.draft.json
```

If credentials are supplied and sign-in does **not** succeed, the crawl aborts
rather than reporting. Every page would be the login screen, and an inventory
built from that is worse than none: it looks complete and describes one page
over and over.

---

# 2 · Merge and strip — `promote_draft`

```powershell
python -m scripts.promote_draft `
  app_inventory/public.draft.json app_inventory/auth.draft.json `
  -o app_inventory/app.json
```

```bash
python -m scripts.promote_draft \
  app_inventory/login.draft.json app_inventory/main.draft.json \
  -o app_inventory/clean.draft.json
```

Takes any number of drafts. Removes third-party embeds (ad and recommendation
widgets, whose text rotates per impression) and the crawl's review blocks.
**It does not delete anything belonging to your application** — an element
flagged as having a weak (fragile) selector is real, and a test may need it, so
it survives with the warning attached under `_selectors_to_improve`, where you
can see and fix it, rather than discovering later that it was silently dropped.

A page captured in two auth states is kept as `page__login` and `page__main`
rather than one silently overwriting the other — those are different states of
one page, not duplicates. The output is a CLEAN DRAFT, not an inventory ready to
commit.

| Flag | |
|---|---|
| `--dry-run` | report what would change; write nothing |
| `--drop-fragile` | delete fragile elements outright. Rarely wanted |

---

# 3 · Measure — `verify_locators`

Opens a real browser (headed by default) and boxes every match — **green**
exactly one, **amber** several, **red** none. Every match is boxed and
numbered, so the picture agrees with the count.

| Flag | Default | |
|---|---|---|
| `--inventory` | from config | verify a different file — **use this for a draft** |
| `--page` | all | one page key only |
| `--selector` | — | check ONE selector without touching the inventory |
| `--url` | — | the path for `--selector` |
| `--only-problems` | off | skip the ones that resolve cleanly |
| `--pause` | `0.6` | seconds to hold each highlight |
| `--headless` | off | no window — for CI |
| `--no-login` | off | public site, or the sign-in page itself |
| `--login-url` and the three selector overrides | | as the crawler |

```bash
python -m scripts.verify_locators --login-url /login --only-problems
python -m scripts.verify_locators --inventory app_inventory/clean.draft.json --only-problems

# one page while debugging
python -m scripts.verify_locators --page products --only-problems

# one selector, without touching the inventory
python -m scripts.verify_locators --selector "a[href='/cart']" --url /products --login-url /login
```

Exit codes: `0` clean · `1` drift · `2` login failed.

**The login page is checked signed out.** A signed-in browser is sent away from
it, so the tool verifies the page at the login path (from the inventory, or
`--login-url`) *before* signing in, marked `(signed out)`, and not again after.
Until 28 Oct 2026 it signed in first, and the login page "did not render" every
night - its selectors were never checked. Another page that only a signed-out
visitor sees (a sign-up page elsewhere) still needs `--no-login`.

## Checking one specific locator

The fastest loop when a selector is wrong — nothing is read from or written to
the inventory:

```powershell
python -m scripts.verify_locators --selector "<a class you found in devtools>" `
  --url /employees --login-url /login `
  --username-selector "input[name='username']" `
  --password-selector "input[name='password']" `
  --submit-selector "button[type='submit']"
```

Try replacements before committing one:

```powershell
--selector "text=Add to cart"
--selector "role=button[name='Sign in']"
--selector "input[placeholder='Search']"
```

## Checking one full page

```powershell
python -m scripts.verify_locators --pause 3 `
  --login-url /web/index.php/auth/login `
  --username-selector "input[name='username']" `
  --password-selector "input[name='password']" `
  --submit-selector "button[type='submit']" `
  --page web_index_php_pim_view_employee_list --only-problems
```

## Verifying a draft rather than the curated file

```powershell
python -m scripts.verify_locators --inventory app_inventory/pim.draft.json --only-problems
```

Without `--inventory` it reads whatever `config.yaml` points at, which is
usually not the draft you just produced.

## The verdicts

| | |
|---|---|
| `OK` | one match |
| `STALE` | zero matches — the selector no longer resolves |
| `AMBIG` | several matches, and the key is **not** declared `multi_match` |
| `FAMILY` | several matches, and it **is** declared — expected |
| `COND` | zero matches, and the key is declared `conditional` — expected |
| `GONE` | zero matches, and the key is declared `removed` — expected |
| `BACK` | one or more matches, and the key is declared `removed` — the removed element is on the page again |
| `PLAN` | zero matches, and the key is declared `planned` — not deployed yet, expected |
| `LIVE` | one match, and the key is declared `planned` — deployed; the nightly update confirms it |
| `PLANNED PAGE` | a `planned_page` that did not load or render — not deployed yet, expected |
| `REDIRECTED` | the page sent us elsewhere; reported once instead of fifty times |

`FAMILY`, `COND`, `GONE` and `PLAN` are why writing those declarations down matters:
they turn fifty false alarms into silence.

**An unexpected multi-match says what it matched.** Under an `AMBIG(n)` (or
`BACK(n)`) line the report lists up to five of the matches - tag, id, classes,
`shown` or `hidden`, and text - e.g.

```
    AMBIG(2)    <key>                        text=<heading text>
                1. <h2.title.text-center> shown "<heading text>"
                2. <a#menu.nav-link> shown "<heading text, other casing>"
```

so the nightly report is enough to choose the element meant. A key meant to be
ONE element (a heading, a message) is fixed by tightening its selector - never by
declaring it `multi_match`, which only silences the drift instead of fixing it.
Only a key meant to be every match (rows, cards, buttons) is a family.

**`text=` selectors: contains vs exact.** In Playwright an unquoted `text=Words`
is a case-insensitive *substring* match: it also catches "Words Catalog", "words"
in a menu, a hidden copy - one site change away from two matches (exactly what
happened on 25 Oct 2026, run #90). The quoted `text="Words"` matches only an
element whose whole text is exactly that. So for an ambiguous contains-match
`text=` key the report prints a `fix:` line with the exact form when that resolves
to one element; and every run lists, as a note (not a failure), the keys whose
contains-match selector resolves today and whose exact form does too - tighten
those before the site adds similar words.

---

# 4 · Curate — the part no tool can do

The crawler leaves `components` and `elements_notes` empty. They are what stop
Agent 2 clicking a 68-match family or reaching for the wrong element. It also
stubs `key_methods`; leave that empty - no agent reads it any more. The tables
below say what to do with every field and block.

Trim hard while you are here: a crawl of a content-heavy page can yield 190
elements, of which a story needs perhaps ten. Every element you keep is prompt
tokens spent on every generated file.

## A curated page

`<KEY-A>` and the rest are PLACEHOLDERS - substitute your application's own
words. They are deliberately meaningless: an example that used plausible names
would be indistinguishable from a real key, and a reader could not tell which
parts of the shape are required and which were invented for illustration.

```json
{
  "pages": {
    "<PAGE>": {
      "url": "/<path>",
      "components": ["<COMPONENT>"],
      "readiness": "<KEY-A>",
      "page_object_file": "pages/<name>_page.py",
      "page_object_class": "<Name>Page",
      "elements": {
        "<KEY-A>": "input[placeholder='...']",
        "<KEY-B>": ".<repeating-class>",
        "<KEY-C>": ".<repeating-class> .<cell-class>:nth-child(3)",
        "<KEY-D>": "role=button[name='...']",
        "<KEY-E>": "text=...",
        "<KEY-F>": "text=..."
      },
      "multi_match": ["<KEY-B>", "<KEY-C>", "<KEY-D>"],
      "conditional": ["<KEY-F>"],
      "elements_notes": {
        "<KEY-B>": "One per row. Read with get_count() or
          get_all_texts(); reach ONE with click_in_row(), never by index.",
        "<KEY-F>": "Rendered ONLY when the search matches nothing -
          the mirror of <KEY-B>. Exactly one of the two is present.",
        "_starting_state": "This table is shared: other users add and delete
          records while a run is in progress. Assert relatively - that the
          record this test created is present - never an absolute count."
      },
      "errors": {
        "<KEY-G>": "the exact text the app shows"
      }
    }
  }
}
```

## Every field of a page, and what to do with it

| Field | What it is | Action |
|---|---|---|
| `url` | Page path only, joined onto `base_url`. Use `{id}` for a template | **keep** |
| `url_sample` | a real address for a templated `url` (`/records/{id}`) | **add** if the page is a template |
| `components` | Jira Components that map to this page — which stories route to it. A story tagged `HR` receives it; others do not, which keeps prompts small. A story's Component is resolved against these names (letter case, singular/plural, one clear misspelling, `components.aliases` - `core/app_context.py`), so spell each name once, the same on every page and in the notes file names; a unit test fails when two of them are one misspelling apart. The crawler leaves it EMPTY; the exploration step writes the story's Component as the project spells it | **fill in.** Without it Agent 2 receives the whole inventory instead of this page |
| **`readiness`** | The ONE element proving the page loaded **in every state it can be in** — the field most often got wrong (below) | **set** |
| `page_object_file` / `page_object_class` | where the page object lives | **keep**, rename if you prefer |
| `always` | `true` for shared chrome (navigation) | **set** on the nav page |
| `elements` | The working set: key → selector. The key is nearly all the signal a generator gets, so it must say what the thing IS | **trim to what tests need** |
| `elements_notes` | Per-key behaviour, traps, starting state — the highest-value field in the file, and the one a crawler can never produce. The crawler leaves it EMPTY | **write this** |
| `key_methods` | legacy field — no agent reads it. Agent 2 reads the real page objects by AST (`_build_sibling_page_object_context()`) instead, so a hand-written list could only drift from the code | **leave empty** |
| `multi_match` | Keys whose selector matches several elements. A declaration, not a fault — measured at crawl time, enforced at generation time; `verify_locators` stops reporting them | **verify** it is right |
| `conditional` | Keys that do not exist on page load: a modal, an error, an empty-state banner — exist only after an interaction | **verify** |
| `removed` | Keys of elements a change story removed, kept only while a test asserts they are gone - written by Agent 0's context update at hand-over | **leave**: missing reads as expected, present again as drift; the nightly inventory update deletes the key once no test names it |
| `planned` | Keys of elements added from the design before they are deployed (`python -m scripts.plan_inventory element ...`). Agent 2 may use them (its PR says so) | **leave**: missing reads as not live yet, never drift; the nightly inventory update takes a key off this list once the element is live |
| `planned_page` | `true` on a page not deployed yet (`python -m scripts.plan_inventory page ...`), with at least one `planned` element - finding one live is the only proof the page is deployed | **leave**: until then the nightly update does not touch the page; then the flag goes and its live elements are added |
| `async_family` | a family the app fills asynchronously; an index pin is never valid | **add** where index 0 may be a loading row |
| `errors` | Validation messages the app shows, so a negative test asserts real text | **fill** if the page has any |
| `implementation_status` | draft marker | **delete** |
| `title_seen` | page title at crawl time | **delete** |

Delete outright, no action needed: `implementation_status`, `title_seen`, and
any `AUTO-DRAFT` suffix on `page_object_file`. They carry no `_` prefix, so they
have to be removed by name.

### readiness — the one to get right

A readiness probe has to hold in **every** state the page can be in. A heading
that a search replaces, or a banner that only shows when a list is empty, is
true in one state and false in another — a probe built on one reports "not
loaded" for a page that loaded perfectly well.

Pick something structural that survives all of them: a search box, a table
container, a page-level heading that does not change.

## The review blocks

The crawler writes review blocks onto each page. Every one follows the same
contract: **flag, do not invent, do not silently drop.** Each names work to do.
Do the work, then delete the block.

| Block | What it means | What to do |
|---|---|---|
| `_unresolved_selectors` | **Measured** on the live page and matched ZERO elements. Wrong as written — the element exists, the locator does not work | Fix each or delete. Nothing else in the file is more certainly broken |
| `_ambiguous_selectors` | One selector was produced for MORE THAN ONE element. Playwright is strict, so this raises at run time. Crawl-time duplicates are already resolved with `nth` | Give each a distinct selector, or declare it `multi_match` if it really is a family; then delete the block |
| `_selectors_to_improve` | Real elements that resolve today, but only as a **structural path** — they describe where an element sat during this crawl, not what it is. Kept deliberately by `promote_draft` | Keep as a TODO, or find a real handle (a class, a role, its text) and delete. `verify_locators --selector` is the fast loop |
| `_unstable_selectors` | No durable handle existed, only a fragile css fallback - a QUALITY warning | Ask for a `data-test` attribute in the app. Failing that, prefer text or role over a path. Delete the block, keep the elements |
| `_fragile_selectors` | The crawl-time form of the row above: located by a structural css path | Same remedy: fix the selectors, delete the block |
| `_selector_strategies` | which ranking tier each selector used | Delete |
| `_unnameable_elements` | The key carries no purpose — `element_alt`, `path4_elements`, `button_button`. They RESOLVE, which is what makes them a trap: they pass every check and tell a generator nothing | Name the ones a test needs and move them back into `elements`; delete the rest |
| `_collapsed_families` | Several keys were folded into one family. Members are listed | Check the collapse was right. If it was not, restore the members from this block |
| `_repeated_widgets_needing_a_handle` | One repeated widget with NO selector matching all its members — the varying part is the element's name, not its position | Find the shared class, add ONE key, declare it `multi_match`, delete the members |
| `_families_without_a_shared_handle` | The older form of the row above | Same remedy |
| `_third_party_elements` | Inside an ad or recommendation embed. Their text rotates per impression | Delete block and elements. `promote_draft` removes these for you |
| `_interaction_required` | Controls that reveal content a DOM snapshot cannot see — a crawler never clicks | Add the revealed elements by hand, and declare them `conditional` |
| `_inventory_conventions` | The five-step checklist, written into every draft (top level) | Work through it, then delete |

## The underscore prefix means two different things

This trips people up, and deleting the wrong ones costs real guidance.

| Where the key sits | What `_` means | Reaches Agents 2 and 3? |
|---|---|---|
| **Page level** — `_selectors_to_improve`, `_third_party_elements`, `_fragile_selectors`, `_unresolved_selectors`, `_families_without_a_shared_handle`, `_unstable_selectors`, `_ambiguous_selectors`, `_selector_strategies` and the other review blocks | a REVIEW ARTEFACT — act on it, then delete it | ❌ stripped |
| **Top level** — `_inventory_conventions`, `_VERIFICATION_STATUS` | a note to a human | ❌ stripped |
| **Inside `elements_notes`** — `_url`, `_naming`, `_shared`, `_test_owned`, `_starting_state` | a note about the PAGE rather than about one element | ✅ **sent, and meant to be — keep them** |

Inside `elements_notes` every other key is an ELEMENT name, so the prefix is
just saying "this one is not an element":

```json
"_starting_state": "...", "_url": "...", "_naming": "..."
```

Those notes are some of the most valuable content in the file — that a URL is a
template and should be reached by clicking a link rather than by inventing an
id, or that a cart is private to its account and therefore safe to assert on.
Deleting those on the "anything with an underscore goes" rule throws away the
guidance that stops the generator inventing a record id or asserting on shared
data.

Only the first two rows are stripped before the prompt, so a half-curated file
degrades to "fewer notes" rather than "actively misleading".

## Selector ranking, and two traps

Ranked in Playwright's own recommended order: test-id, `getByRole`,
`getByLabel`, aria-label, placeholder, alt, title, then css `#id` / `[name=]`,
then text, then a css path. Anchors prefer their `href`, which is exact and
immune to markup inside the link. XPath is never emitted.

Two traps worth knowing, both of which produced locators that matched nothing:

- **An icon-only control has no accessible name at all**, so `role=button[name=…]`
  cannot match it. Use its id.
- **An icon INSIDE a control poisons the name.** A CSS `::before` glyph is folded
  into the accessible name but is invisible to `textContent`, and an icon font
  rendering from ligature text prefixes the glyph name onto it. Elements with an
  icon descendant are located by attribute instead.

## Working with a repeated widget

A table, a product grid and a list of cards are **one widget**, not N elements.
The crawler folds siblings into a family where it can find a handle. Once you
have `rows` plus a cell family, a page object reaches one member by what it
SAYS, never by index:

```python
def remove_by_name(self, name: str) -> None:
    self.click_in_row(self.sel("<KEY-B>"), name,
                      self.sel("<KEY-D>"))

def count(self) -> int:
    return self.get_count(self.sel("<KEY-B>"))
```

Indexing across two families only works if they run in true lockstep, one
member each per row — and pages break that routinely. A listing that renders
each row's controls twice, once in the row and once in a hover overlay, gives
one family twice the members of its neighbour.

---

# 5 · Watch for drift — `check_inventory_staleness`

The same measurement, built for CI. Reports; never edits.

```powershell
python -m scripts.check_inventory_staleness --fail-on-drift
python -m scripts.check_inventory_staleness --json reports/drift.json
```

Diffs the committed inventory against the live DOM: stale selectors, untracked
test-ids, unreachable pages; `--compare` adds the live elements no selector
covers. `verify_locators` stays the tool to **see** a page's selectors
highlighted.

It never regenerates. A regenerated draft carries none of your curated notes,
families or conditionals, so a tool that "fixed" drift by regenerating would
delete exactly the knowledge that makes the inventory worth having.

**It is the one nightly crawl (X10, 14 Nov 2026).** The `Inventory Health`
workflow runs it with `--compare --fail-on-breakage --json`, keeps the report
(`inventory-drift-report`) and starts the **Agent 0 drift job** with it (`mode`
= `drift`, `drift_report_run` = its run), which traces the drift to the
affected tests and acts on the report selectively: `scripts.propose_inventory_update`
opens one pull request (core/inventory_update.py, see "Inventory update" under
Change stories in GUIDE.md) - a stale selector replaced when the crawl finds the
same-named element, a stale key no code names removed, uncovered elements
added, a page where most selectors are stale left alone. Notes, families and
conditionals stay. You review and merge it. Before X10 the drift job crawled the
same pages again, signed out (it signed in at the root, where this application
has no login form).

It reads the application as the tests use it:

| | |
|---|---|
| signed in | at the login page the inventory records (`--login-url` overrides); pages served at that path are read first, signed out. A failed login prints `LOGIN FAILED`, writes no report and exits 2 |
| every page | `always` pages with an address (a menu on every page) too - their keys are read there, never compared |
| rendered | a page whose expected keys (not `conditional`, `removed` or `planned`) do not resolve - at least two - within 15 s is listed under *pages not rendered*: not stale, not drift, never proposed for removal |
| unreachable | a page that does not load is printed with its reason (`[page] not read - HTTP 404`, or `navigation failed: TimeoutError`) and listed as *gone (not found)* - a 404 or 410 - or *not read just now* (a timeout, a refusal, a server error). Only a gone page seeds Agent 0's drift analysis; a page not read just now is reported, and read again the next night |
| invalid | a selector the browser rejects reads `INVALID`, never stale - a stale key is proposed for removal, an invalid one needs fixing |
| ambiguous | each `AMBIG` line lists what it matched, and a `fix:` line when the exact `text="..."` form matches one |
| read again | under `--compare`, a page with uncovered elements is loaded a second time and given up to 15 s, as the first reading is, to render and show each missing element. A new element gone on that load is printed `TRANSIENT`, kept out of `new_elements` and listed under `new_element_declarations.<page>.transient`: never proposed, healed from or hinted (L59). A new element whose selector that load counts on more than one node, and that is not declared `multi_match`, is listed under `new_element_declarations.<page>.unstable`: listed by the update as having no durable selector, never added (a second node of a key pinned `>> nth=0` reads as uncovered). So is a link selector (`a[href='..']`, `a[href^='..']`, narrowed or not by `:text-is`) that also matches a link a key covers - this page's, an `always` page's or another page's - a declared family included (`introspect.overlaps_a_key`, from the marks the first reading left). A second load that fails, lands elsewhere or does not render judges nothing |

Exit codes: `0` clean; `1` under `--fail-on-breakage` when something would break
a test (stale, ambiguous, invalid or returned selectors, a page gone or not
rendered - a new element alone does not, nor a page not read just now), or
under `--fail-on-drift` when anything was found; `2` login failed; `3` unknown
`--page`; `4` under `--fail-on-breakage` when nothing would break a test but a
page was not read just now (an incomplete reading, not drift). The report's
`pages_not_read` lists those pages; `breaking` counts only gone ones.

Both tools honour `multi_match`, `conditional`, `removed` and `planned`, so a
declared family, an element shown only after a click, one a change story removed
and one not deployed yet read as expected rather than as a fault - a removed
element on the page again reads as drift (`BACK`), a planned one found as
`LIVE`, and a `planned_page` not deployed yet as `PLANNED PAGE`. With
`--only-problems` none of those expected readings prints a line of its own; the
summary at the end counts them apart from the keys that resolve to one element
(*N read as their declaration states: 1 gone, as declared removed (page.key);
…*), so a removal that has been deployed shows in the nightly report.

## The Inventory Health summary

When the verifier does not pass, `Inventory Health` asks whether the
application itself was up - the same application health check Agent 4 uses
(`scripts/app_probe.py`: the pages and elements in
`app_under_test.health_check`, a browser and no model, so no token is spent).
Its summary (`scripts/inventory_health_report.py`) then reads:

| Summary | Means | Do |
|---|---|---|
| ✅ Inventory healthy | every selector read as expected: one element, or what its declaration states (removed, conditional, planned, a family). The verifier's summary counts the declared readings apart and names each key declared removed and measured gone | nothing |
| ❌ Selector drift detected | stale, ambiguous, invalid or returned selectors, or a page gone (it answered "not found") or not rendered, on an application that is up (or the check could not run) | a stale or replaced key: the inventory-update pull request proposes it when Agent 0 is on; the rest by hand, as the summary says |
| ⚠️ Login failed — inventory NOT checked | the verifier could not sign in; the check found the application up | check the login secrets of the role it signs in as (`APP_USER_<ROLE>` / `APP_PASSWORD`) and the login form's selectors |
| ⚠️ Some pages were not read — not drift | nothing that was read would break a test, but some page answered with a timeout, a refusal or a server error (the output lists it under `not read just now`; the verifier exits 4). On 4 Dec 2026 five pages answered HTTP 521/525 while the rest of the application was up, and the summary called it drift. The run is **not** red: the pipeline health issue gets the alert `pages-not-read-inventory-health`, which the next check that reads every page closes. Red only when the alert cannot be posted | **change nothing** in the inventory; if the same pages stay unread night after night, open them in a browser - the application's server is the problem. Agent 0 seeds nothing from them |
| ⚠️ The application is not up — inventory NOT checked | the check found the application not serving its own pages; the summary says what the browser was shown. The run is **not** red: the pipeline health issue gets the alert `application-unavailable-inventory-health` (X9), which the next check with the application up closes. Red only when the alert cannot be posted | **change nothing** - neither drift nor credentials; the next night checks again |

A report read while the application was not up is not kept or handed on (its
uncovered elements would be the outage page's), nor is a one-page run's.

When the first reading did not pass and the check found the application up,
the verifier runs **once more** (X9: on 12 Nov 2026 a login form slow to render
read as a failed login, and the re-run by hand was green). The summary is the
second reading, with a note quoting what the first one found; both outputs are
in the run's artifact.

---

## When it goes wrong

**Every selector reports STALE.** Check `base_url` for a trailing slash, and
that the crawl reached the page. A sign-in wall or a bot check returns a page
that loads fine and contains none of what you expected. Re-run with `--headed`.

**Nothing improved after a fix.** The crawler runs at GENERATION time. Fixing
it changes nothing about a file already written — re-crawl, then verify with
`--inventory` pointed at the new draft.

**A public site fails at login.** Pass `--no-login`. Also needed for the
sign-in page itself.

**Selectors look like `body > div > div > div > p`.** The page offers no test
hooks, no ids and no stable classes. Ask for test attributes if you can;
failing that, prefer text or a role over a path.

**Selectors contain generated ids** like `oxd-input-1234` or `ember-4021`. The
crawler skips framework-generated ids deliberately — such an id changes on the
next build.

**A crawl finds far more pages than expected.** Lower `--max-depth`.

**A site with heavy bot protection** will serve CAPTCHAs and rate limits within
a few pages, and A/B-tested markup means a selector verified today may be
absent tomorrow for a reason that is not staleness. Worth reading the site's
terms first.

---

## What is not here

The wider framework — agents, validators, generated tests — is a separate
concern (GUIDE.md). These tools produce the inventory those consume, and stand
on their own for anyone wanting a measured, curated map of an application's
elements.

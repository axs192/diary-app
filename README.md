# diary-app

Family diary: weekly meal plans, a recipe library (with import from a few
allowed sites), a pantry and a shopping list generated from the plan, and the
family's Outlook calendar on a kitchen-screen Today page. It is a
server-rendered FastAPI app behind a household PIN, built for a kitchen iPad
and also usable from phones. See [Installing on the iPad](#installing-on-the-ipad).

## Licence

GNU Affero General Public License v3.0 or later (`AGPL-3.0-or-later`); see
[LICENSE](LICENSE). The licence covers the code only. See
[NOTICE](NOTICE) for third-party content (including recipes imported from
sites such as BBC Good Food, which stay the property of their owners).

## Local development

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env            # dummy values only; .env is git-ignored
uv run --env-file .env uvicorn --factory diary_app.app:create_app --reload
```

Checks (also run in CI):

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run bandit -q -r src
uv run python -m unittest
```

Code follows the [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html),
enforced by ruff.

## Deploying to a Proxmox LXC

One-time setup, as root in the LXC.

First, create a normal admin account so day-to-day work (including deploys)
doesn't happen as root. Debian LXC templates often omit `sudo`:

```bash
apt update && apt install -y sudo
adduser admin                  # prompts for a password; pick any username
usermod -aG sudo admin
```

Then log in as `admin` and run the rest with `sudo -i` (or stay as root):

```bash
apt install -y git curl
# uv into /usr/local/bin so the service user can run it too
curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh

# System account with no password or login shell; home holds uv's cache
adduser --system --group --home /var/lib/diary --shell /usr/sbin/nologin diary

# Clone as the service user so file ownership is right from the start
install -d -o diary -g diary /opt/diary-app
runuser -u diary -- git clone https://github.com/axs192/diary-app /opt/diary-app

install -d -m 0750 -o root -g diary /etc/diary-app
install -m 0640 -o root -g diary /opt/diary-app/deploy/diary-app.env.example /etc/diary-app/diary-app.env
/opt/diary-app/deploy/creds.sh household_pin      # the PIN you'll type on each device
/opt/diary-app/deploy/creds.sh session_secret --generate   # signs the login cookie

cp /opt/diary-app/deploy/diary-app.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now diary-app
```

Each deploy:

```bash
sudo /opt/diary-app/deploy/deploy.sh
```

This fetches `origin/main`, hard-resets the checkout, runs `uv sync --frozen
--no-dev`, restarts the service and polls `/health`.

### Testing an unmerged branch on the LXC

`deploy.sh` always resets to `origin/main`. To try a branch on the iPad, run
git as the service user (the checkout belongs to `diary`; running git as
root fails with "dubious ownership"), then restart:

```bash
runuser -u diary -- git -C /opt/diary-app fetch origin <branch>
runuser -u diary -- git -C /opt/diary-app reset --hard origin/<branch>
(cd /opt/diary-app && runuser -u diary -- uv sync --frozen --no-dev)   # new packages
systemctl restart diary-app
```

Run `sudo /opt/diary-app/deploy/deploy.sh` afterwards to return to `main`.
Force-close the Home Screen app on the iPad so it does not show a cached page.

### Credentials

Secrets are [systemd credentials](docs/systemd-credentials.md): encrypted
files in `/etc/diary-app/creds/` (outside the git checkout, so deploys never
touch them), decrypted by systemd into a private directory only the service
can see. Create or rotate one with `sudo deploy/creds.sh <name> [--force]`,
then `systemctl restart diary-app`. The app fails to start if `household_pin`
or `session_secret` is missing, and `GET /config-check` reports whether it is set without ever
returning the value. Non-secret settings stay in
`/etc/diary-app/diary-app.env`. **Upgrading an existing install?** Follow
the step-by-step guide in [docs/systemd-credentials.md](docs/systemd-credentials.md).

Local development still uses a git-ignored `.env` file (dummy values only).

## Today (the kitchen screen)

`/home` is the screen the kitchen iPad sits on. **Kids' diary** has a block for
each person whose role is *Child* (set it in Settings > People & colours, where
you can also change a role or remove someone), with their events today and
tomorrow. **Coming up** lists each day after today with its events and a line
saying where each adult is. **Tonight** shows today's planned dinner. Tap an
event for its own page (who, when, the notes you wrote in Outlook). How far
ahead Coming up looks (until Sunday, 7 days or 14) is in Settings > This device;
the calendar sync window (Settings > Calendar) must cover it. Settings > This
device can also hide event notes from the event page (on by default), since
notes may hold private things and the screen is on a wall. The page
refreshes itself every five minutes.

**Where adults are.** Add an event titled `Alex : [London]` (name, colon, place
in square brackets, nothing else) on the days Alex is somewhere other than
home; any word works (`[Off]`, `[Leeds]`). A weekday with no such event shows
**WFH**, and weekends show nothing unless marked. These marker events are not
listed as ordinary events. Until the calendar has synced once no "WFH" is shown,
so a diary that is not connected does not claim everyone is home. Reminders are
not here yet: they come with the email phase.

## Calendar (Outlook)

The Calendar tab shows the family's Outlook.com calendar, one week at a time.
A systemd timer copies the chosen calendars into the database every 15
minutes (`diary-app sync-calendar`); the pages only read that copy, so they
never wait for Microsoft. The only thing written back is a school event you
choose to add (see School). Who an event is for comes from its
title, `Mum : Swimming` (a name, a colon, then what it is): another word
before the colon, as in `Birthday : Nan`, becomes a tag for the whole family,
and a title with no colon is listed under **Needs a name**. Outlook
categories are not used, because the iPhone app cannot set them. If Outlook uses a different word for someone, pick it in their **Called this in Outlook** dropdown in Settings (it lists the words found in the synced titles). Setup (app
registration, `diary-app login-outlook`, the timer, choosing calendars) is in
[docs/outlook-setup.md](docs/outlook-setup.md). With no `MS_CLIENT_ID` set the
rest of the app works as before and the Calendar tab says it is not connected.
How far back and ahead to copy (default last week, this week and next) is a
setting in Settings > Calendar.

## School

The School tab lists what is coming up at school, grouped by month, beside the
latest news. Which school is typed into **Settings > School**: the address of
its calendar feed (`.ics`) and, optionally, of its news page. Nothing about a
particular school is in the code. A systemd timer reads them every 6 hours
(`diary-app sync-school`); the pages only read that copy. With Outlook
connected, each event has an **Add** button: choose who it is for and it goes
on the family's Outlook calendar as `Name : what`, so it reaches everyone's
phones. News posts open
inside the app; attachments and links are offered on phones only, because the
kitchen iPad is locked to the diary. News is read from the page layout of one
common school website system, so another school's news page may not work (the
calendar feed is a standard and should). Repeating events in a feed show their
first date only. Setup is in [docs/school-setup.md](docs/school-setup.md).

## Shopping and the pantry

**Pantry.** Each item holds a real amount (4 tins, 3 onions, 500 g pasta, 1 jar
of cumin), a shelf (Fridge, Cupboard, Freezer, Spices, Baking) and an optional
use-by date. Items due within three days appear in a **Use soon** box with
recipes that use them. Nothing is added to the shopping list automatically
when stock runs low; each pantry row has an **Add to list** button instead.

**Generating the list.** On the Shopping page, tick the days to shop for (days
from today with a dinner start ticked) and press **Generate list**. It adds up
what those dinners need and compares that with the pantry:

- enough in the pantry: the item is listed under **Already in the pantry**,
  closed, so a wrong match can be noticed;
- some in the pantry: only the shortfall is listed ("300 g, have 100 g");
- the pantry holds it in a different unit (a jar where a recipe says a tin):
  it counts as covered, and the row says what is held;
- none in the pantry: the whole amount is listed.

The list is a snapshot of that moment: changing a meal later does not change
it until you generate again. Generating again replaces the generated rows,
keeps your own items, and keeps ticks on anything still needed in the same
unit. Rows are grouped by aisle in collapsible sections, each showing only a
name and a quantity and unit ("Carrots 750 g", "Chopped tomatoes 3 tins").
Ticking only crosses an item off; **Done shopping** then adds the ticked items
to the pantry (to a matching item in the same unit, or as a new item on a
shelf that suits its aisle) and clears them. **Copy for online order** shows
the list as plain text in a box, one item a line with the amount first
("2 Onions", "400 g Pasta") and no aisle headings: tap it to select everything, then press and
hold to copy (iOS 9 cannot copy from script).

**Cooked it.** Each planned dinner on Meals has a **Cooked it** button that
takes the ingredients out of the pantry (never below zero; only items in the
same unit are touched) and records exactly what it took, so **Undo** puts back
the same amounts. A cooked day is left out of generated lists.

**Units.** Recipes mix units, so ingredient lines are converted to metric when
read (`ingredients.py`): 1 oz = 28.35 g, 1 lb = 453.6 g, 1 UK fl oz = 28.41 ml,
1 UK pint = 568 ml, 1 cup = 250 ml, 1 tbsp = 15 ml, 1 tsp = 5 ml; kilograms and
litres are shown from 1000. Tins, jars, packs, bags, bottles, pots, bunches and
the like are counted, not weighed ("400g can tomatoes" is 1 tin).

**Limits to know about.** The parser is deliberately simple. A line it cannot
read ("salt and pepper", "juice of 1 lemon") is listed as written, with no
amount, and is never guessed at. Names are matched by whole words, so "Milk" in
the pantry also covers "coconut milk" (and "Pasta" covers "pasta sauce"); an
ingredient and the pantry must use the same unit to be compared, so there is
no conversion between a tin and grams. The same item in two units stays two
rows. Aisles come from a small keyword table, and anything it does not know
falls under "Other".

## Installing on the iPad

The main display is a 1st-generation iPad mini (iOS 9.3.5, Mobile Safari 9)
left on in the kitchen.

1. Open the app's address in **Safari** and log in with the household PIN.
2. Tap Share, then **Add to Home Screen**, and open it from the new icon. It
   runs full screen with no address bar. Log in again inside this Home Screen
   app: iOS 9 can keep a separate cookie jar from Safari.
3. Settings > Display & Brightness > **Auto-Lock: Never**, and keep the iPad
   on a charger.
4. Settings > General > Accessibility > **Guided Access**: turn it on, set a
   passcode, then triple-click the Home button inside the app to start it.

**Why the app ships one script.** In an iOS 9 Home Screen app, tapping a plain
link opens Safari, and Guided Access blocks leaving the app, so taps appeared
dead. `src/diary_app/web/static/app.js` (loaded on every page) intercepts
clicks on same-origin links and navigates in place; external links are left
alone. Forms are plain `POST` then `303` redirects, which stay inside the app.

## Self-healing (24/7 display)

`app.js` keeps the kitchen display usable without anyone touching it:

- **Reconnecting.** Every 30 seconds it asks `/health` (using
  `XMLHttpRequest`). If that fails or times out, a full-screen
  "Reconnecting…" screen covers the page and it keeps asking every 30 seconds,
  then reloads the page once the server answers. Safari's own error page is
  never left on screen.
- **Scheduled reload.** The page reloads 6 hours after it loaded, or at 3 am
  local time if that comes first, to shed any memory built up. A reload waits
  while someone has been typing in the last 5 minutes, and until the server is
  reachable.
- **Error banner.** A script error shows a small dismissible banner (message,
  file and line), because the iPad has no Web Inspector. Set
  `ERROR_BANNER=false` in `/etc/diary-app/diary-app.env` (then restart the
  service) to hide it.

- **Meals tabs.** Ideas / Favourites / My meals at the bottom of the Meals
  page are real links, so they work with no script. With `app.js` they fetch
  just the list from `GET /meals/library` (same query as the page, shared in
  `meals._library_context`) and swap it in place, so a tab tap is not a page
  load. If the fetch fails, the tab falls back to a normal page load. Note the
  list is most of the page's weight, so this removes the navigation (and the
  black backdrop it flashed on the iPad), not the cost of drawing the list.
  If a large library still feels slow, paginate the list.

- **In-place forms.** A form marked `data-swap="<id>"` (the Shopping page's)
  is posted in the background with `_fragment=1`, and the server answers with a
  `303` to a fragment of the page, which replaces that element. The page keeps
  its scroll position and does not flash. Without the script, or if the request
  fails, the same form is an ordinary post and redirect (a failed swap reloads
  the page rather than resubmitting, in case the post already reached the
  server).
- **Open sections stay open.** A swap puts back which `<details id>` sections
  were open, so ticking an item does not close the aisle being worked through.
  (A full page load starts with them closed, apart from one named in `?open=`.)
- **Select-all boxes.** A box marked `data-select-all` selects its text when
  tapped, ready for press-and-hold Copy.

Not yet done: saving UI state in `localStorage`. There is no client-side state
worth saving yet (every view is its own URL); add it when a feature needs it.

## Front-end rules (iOS 9 / Safari 9)

There is no build step or bundler, so what is written is what the iPad runs.
Everything the iPad loads must work in Mobile Safari 9 and still work in
current phone browsers.

- **JavaScript:** the only script is hand-written ES5 in `static/app.js`; no
  inline scripts, no other files. Use `var` and `function`. No arrow
  functions, classes, template literals, `let`/`const`, `async`/`await`,
  default parameters, spread, destructuring or `for...of`.
- **APIs:** no `fetch` (use `XMLHttpRequest`), `Element.closest`,
  `Array.includes`, `String.includes`/`startsWith`, `NodeList.forEach`,
  `Object.entries`/`values` or `Promise.prototype.finally`. Prefer plain
  callbacks over `Promise`. Add a small targeted polyfill only if unavoidable.
- **CSS:** no grid, no flex `gap`, no custom properties (`var(--x)`), no
  unprefixed `position: sticky`. Flexbox with margins is fine. Fonts are TTF
  (no WOFF2).
- **Page changes:** every tap is a full page load, so the page colour is set
  inline in `base.html` (ahead of the stylesheet) to avoid flashing the
  browser's backdrop, and `app.css` asks modern browsers to cross-fade
  (`@view-transition`; iOS 9 ignores it). Keep that colour in one place.
- **Pages:** server-rendered; every action is a plain form `POST` that answers
  with a `303` redirect, and must still work without the script (the script
  only upgrades some forms to swap in place, see Self-healing above). Prefer
  native elements (`<details>`) to JavaScript.
- **Guard rails:** `tests/test_app_js.py` fails if `app.js` uses modern syntax
  or APIs, and the `Ios9SafetyTest` classes fail on extra scripts, grid or
  flex gap. `tests/test_app_js_behaviour.py` runs the real `app.js` under Node
  in a small fake browser (`tests/js/`) to check links, the overlay, the
  reloads and the banner; it needs `node` (CI has it; locally it skips
  without it). Nothing here counts as working until it is tried on the iPad.

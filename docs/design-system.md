# Netra-I Design System

The rules and building blocks for every page. All pages now use it; the old
`base.html` and `style.css` are in `archive/`.

**Redesigned so far:** faculty dashboard; sign-in flow (login, register, email verification, password change and first-login onboarding); taking an exam (access key, system check, instructions, the paper, submit); student dashboard; result page; student profile (student and staff views); exam management (exam page, analytics, new exam, add questions, question splitter); students and reports (students, edit student, batch report, leaderboard); administration (overview, faculty, all students, all exams, SQL console); landing page. That is every page.

**Built on it since (December 2026):** live console, marking written answers, the SQL and Python question editors, Practical exams (list, new, workspace), the Updates panel in the sidebar, the sign-in page in three columns, the animated exam hall on the landing page, the pre-exam check on one screen, the three-column exam page with SQL and Python answers, and the ID card step. These pages use the same tokens and shells; the staff pages (live console, marking, editors, practical) are not yet listed in `REDESIGNED` in `tests/test_design_system.py`.

---

## Principles

- **Quiet chrome, loud data.** Neutral surfaces, hairline borders, the numbers
  and states a person needs at the top of the page.
- **One accent, used for action.** Cobalt marks what you can press and where
  you are. Status has its own colours (green, amber, red) so "live" or
  "flagged" never competes with a button.
- **State in form, not only in numbers.** Badges, stripes and switches show
  what needs attention before anyone reads.
- **Borders before shadows.** Shadows are for things that float (menus,
  dialogs, toasts). Corners stay small: 6 px controls, 8 px panels.
- **Both themes are designed.** Dark is graphite with a lifted cobalt, not an
  inverted light theme.

---

## Files

```
frontend/static/css/ds/
  fonts.css        @font-face for the three typefaces (served from vendor/fonts)
  tokens.css       primitives → semantic tokens, light + dark
  base.css         reset, typography, focus ring, reduced motion, [hidden]
  layout.css       app shell: sidebar, Updates panel, top bar, page column, grids,
                   drawer; auth shell and the sign-in page (form + camera)
  components.css   buttons, switches, inputs, badges, panels, stats, tables,
                   cards, feed, menus, toasts, empty states, bar chart; page
                   parts: integrity, timeline, marking, live console, SQL
                   result tables and question editor, Practical exams
  public.css       landing page (hero, animated exam hall, sections)
  exam.css         the exam runtime (pre-exam check, ID card panel, paper,
                   SQL and Python answers, camera column, connection banner,
                   dialogs) and the access-key gate
frontend/static/js/ds/app.js        theme menu, dropdowns, drawer, nx.toast(), nx.confirmPress()
frontend/static/js/ds/updates.js    the Updates panel (polls every 30 s while visible)
frontend/static/js/attempt_events.js  one attempt's flags as a timeline (analytics review, live console)
frontend/static/js/sql_runner.js · py_runner.js  Run in the browser: sql.js / Pyodide in a Web Worker
frontend/static/js/pages/<page>.js  page behaviour (no inline scripts)

frontend/templates/
  layouts/app.html          the app shell (sidebar); signed-in pages extend this
  layouts/auth.html         sign-in shell (brand panel + form); set uses_face = True
                            before extending to load the face-liveness client
  layouts/public.html       landing page: brand bar, theme menu, Sign in
  layouts/exam.html         distraction-free exam shell: no sidebar, no account
                            menu; takes body_class and uses_face
  partials/                 theme_init, csrf, sidebar, topbar_end, theme_menu, toasts
  components/ui.html        Jinja macros: button, badge, integrity_badge, stat,
                            page_header, empty_state, initials, score_chart
```

Every layout loads only the design-system CSS: no Bootstrap and no legacy stylesheet.

---

## Tokens

Components use **semantic tokens only**. Primitives (`--cobalt-600`,
`--slate-200`, `--graphite-900` …) exist to define the semantic ones and are
never referenced from components. A theme changes tokens and nothing else.

| Token | Use |
|---|---|
| `--bg-canvas` | App background |
| `--bg-surface` | Panels, tables, sidebar |
| `--bg-subtle` | Table headers, wells, segmented controls |
| `--bg-raised` | Menus, dialogs, toasts |
| `--bg-hover` / `--bg-pressed` / `--bg-selected` | Interaction states |
| `--border` / `--border-strong` | Hairlines / input outlines |
| `--text` / `--text-muted` / `--text-subtle` | Primary / secondary / captions |
| `--accent` / `--accent-hover` / `--accent-subtle` | Cobalt: actions, current nav, focus |
| `--text-on-accent` | Text on an accent fill |
| `--success` `--warning` `--danger` (+ `-subtle`) | Status only, never for actions |
| `--chart-1` / `--chart-2` / `--chart-grid` | Data series and gridlines |
| `--shadow-xs` `--shadow-sm` `--shadow-overlay` `--shadow-thumb` | Elevation |
| `--focus-ring` | The 3 px focus and "current step" halo (`box-shadow: 0 0 0 3px var(--focus-ring)`) |
| `--scrim` | Behind the drawer, dialogs and exam overlays |

**Theme selection.** No `data-theme` on `<html>` follows the device.
`data-theme="light"` or `"dark"` forces one. The choice is stored under
`localStorage["netra-theme"]` ("light", "dark", or absent for the device) and
applied before first paint by `partials/theme_init.html`.

**Adding a token.** Define it on the bare `:root` (light) *and* in both dark
blocks, which must stay identical. `tests/test_design_system.py` enforces
both, and checks AA contrast for every text pairing.

### Scales

| | Values |
|---|---|
| Type | `--text-2xs` 11 · `xs` 12 · `sm` 13 · `base` 15 · `md` 17 · `lg` 20 · `xl` 24 · `2xl` 30 · `3xl` 40 px |
| Space (4 px grid) | `--space-1` 4 · `2` 8 · `3` 12 · `4` 16 · `5` 20 · `6` 24 · `8` 32 · `10` 40 · `12` 48 · `16` 64 |
| Radius | `--radius-sm` 4 badges · `md` 6 controls · `lg` 8 panels · `xl` 12 dialogs · `full` pills |
| Motion | `--duration-fast` 120 ms hover/press · `base` 180 ms menus · `slow` 260 ms drawers/entrance; `--ease-out`, `--ease-in-out` (pulses) |
| Line height | `--leading-tight` 1.2 · `snug` 1.35 · `normal` 1.55 |
| Shell | `--sidebar-width` 236 px · `--topbar-height` 56 px · `--page-max` 1360 px |
| Layers | `--z-sticky` 20 · `--z-drawer` 40 · `--z-menu` 50 · `--z-toast` 60 |

### Typefaces

| Role | Face | Token |
|---|---|---|
| Display: page titles, stat values | Instrument Sans 500–700 | `--font-display` |
| Interface: everything else | IBM Plex Sans 400–600 | `--font-body` |
| Data: PRNs, keys, timers, table headings | IBM Plex Mono 400–500 | `--font-mono` |

All three are bundled in `static/vendor/fonts`. Use `.nx-num` or
`font-variant-numeric: tabular-nums` wherever digits line up.

---

## Components

Import the macros with `{% import 'components/ui.html' as ui %}`.

| Component | Use |
|---|---|
| `ui.button(label, href=None, variant='secondary', size='md', icon=None, icon_only=False)` | `primary` for the page's main action (one per view), `secondary` for others, `ghost` for toolbar and row actions, `danger` for destructive confirmation. Icon-only buttons get the label as `aria-label`. |
| `ui.badge(label, tone, live=False, plain=False)` | Status. Tones: `neutral`, `accent`, `success`, `warning`, `danger`. `live=True` pulses; `plain=True` drops the fill. |
| `ui.integrity_badge(i)` | Integrity rating from `services/integrity.py` ("High 92") as a toned badge with the reasons in the title; a muted dash when there is none. |
| `ui.stat(label, value, icon, unit, note, meter, meter_tone='accent', i=0)` | Summary numbers. `meter` (0–100) draws a progress bar (`meter_tone='success'` for green); `i` staggers the entrance. |
| `{% call ui.page_header(title, meta) %}…actions…{% endcall %}` | Top of every page. |
| `{% call ui.empty_state(title, body, icon) %}…button…{% endcall %}` | Any list or chart with nothing to show. Say what will appear and how to add the first item. |
| `.nx-panel` + `__head` `__title` `__sub` `__actions` `__body` | Content sections. |
| `.nx-table` (+ `.nx-table--stack`, `data-label` on cells) | Tables; `--stack` turns rows into blocks on phones. |
| `.nx-switch` (`data-state="partial"`) | On/off settings that save immediately. |
| `.nx-segmented` | Switching between views of the same data. |
| `.nx-attention__item.nx-tone-*` | "Needs attention" links with a severity stripe. |
| `.nx-menu` + `data-nx-menu-toggle="<id>"` | Dropdowns; keyboard and Esc handled by `app.js`. |
| `nx.toast(message, tone)` | Feedback after an action. Errors stay until dismissed. |

### Forms (sign-in flow)

| Component | Use |
|---|---|
| `.nx-form`, `.nx-form-row`, `.nx-field`, `.nx-label` (+ `__aside`), `.nx-help` | Form structure; `.is-invalid` on a field shows its help text as the error |
| `.nx-input-wrap` + `[data-reveal="<input id>"]` | Password with a show/hide button (`js/pages/auth_forms.js`) |
| `form[data-validate]` | Inline validation from the inputs' own `required` / `minlength` / `pattern` / `type`; no browser bubbles |
| `.nx-alert.nx-tone-*` | Inline notice inside a form |
| `.nx-otp` | Six one-digit boxes with paste support (`js/pages/verify_otp.js`) |
| `.nx-steps` | Multi-step flows; `aria-current="step"` on the current one, `.is-done` before it |
| `.nx-checklist` (`li.is-ok`) | Live requirements, e.g. password rules |
| `.nx-face` (`__stage`, `__oval`, `__status`, `__dots`, `__actions`) | Camera capture for the face-liveness client |
| `.nx-divider` | Labelled separator ("Or sign in with your face") |

### Student dashboard

| Component | Use |
|---|---|
| `.nx-select` | Native `<select>` styled like an input, with a chevron |
| `.nx-trend` (`__row`, `__track`, `__fill--pass/--fail`, `__mark`) | One bar per result with a tick at the pass mark; set `--w` and `--at` |
| `.nx-dl` | Label / value pairs ("Your details") |
| `.nx-tone-neutral` | Grey stripe for informational attention items |

Exam state for a student (open, upcoming, in progress, submitted, result out,
invalidated, closed) comes from `backend/services/student_dashboard_service.py`.
Offer only the action the server will accept for that state.

### Result page and profile

| Component | Use |
|---|---|
| `.nx-result` (`__score`, `__pct`, `__bar`, `__facts`) | Score card: percentage, points, pass/fail, bar with pass-mark tick, counts |
| `.nx-review` (`__item--correct/--incorrect/--skipped`, `__opt.is-correct/.is-wrong`) | Answer review; every question on the paper, skipped ones included |
| `.nx-prose`, `.nx-code` | Question and option text. Render it with the `qtext` filter (`backend/services/text_format.py`), which escapes everything and then adds back fenced and inline code |
| `.nx-count` | Count inside a segmented button |
| `.nx-reset` | Staff password reset in two steps, showing the temporary password once |

Stored times are UTC: print them with the `localtime` filter, e.g.
`{{ se.submitted_at|localtime('%d %b %Y, %H:%M') }}`.

**Confirmations.** Don't use `window.confirm()`, `alert()` or `prompt()`.
Give the button `data-nx-confirm="End now?"`: inside a form it is wired
automatically (first press arms it, second press within 4 s submits); for a
scripted action call `nx.confirmPress(button)`, which returns true on the
second press. Report results with `nx.toast()`.

### Dialogs and exam management

| Component | Use |
|---|---|
| `<dialog class="nx-dialog">` (`--wide`, `__head`, `__title`, `__body`, `__foot`) | Modal work: open with `showModal()`. The browser traps focus, closes on Esc and makes the page inert |
| `ui.score_chart(bands)` | Score-band bar chart as SVG; bands from `dashboard_service.band_counts()` |
| `.nx-choice` + `__item` (`--row`, `--3`) | Radio or checkbox cards; the checked one is highlighted with `:has()` |
| `.nx-chips` / `.nx-chip[aria-pressed]` | Quick values for a number input |
| `.nx-drop` | File drop zone: a `<label for>` the hidden file input, so click and keyboard work natively |
| `.nx-key` | An access key, large and selectable |
| `.nx-disclosure` | A panel that opens with `<details>` |
| `.nx-picker-grid` / `.nx-pick` | Selectable people in a dialog |
| `.nx-input-unit` | Number input with a unit (`min`, `%`) inside it |

| `.nx-filterbar` | Search and selects on one row (GET form; selects submit on change) |
| `.nx-bulkbar` | Actions for ticked rows; shown while anything is selected |
| `.nx-sort` in a `<th>` | Sortable column; set `aria-sort` on the `<th>` |
| `.nx-cell-input` | Inline-editable table cell (read-only until an edit switch is on) |
| `.nx-podium`, `.nx-rank` | Leaderboard top three and rank chips; equal scores share a rank |

Server-read checkboxes: an unticked box sends nothing, which the server
treats as its default. Follow each with `<input type="hidden" name="…"
value="false">` (see the `toggle` macro in `faculty/create_exam.html`).

### Staff review and live console

| Component | Use |
|---|---|
| `.nx-integrity` + `ui.integrity_badge` | Clickable integrity rating; `.nx-integrity-bands` (counts per band) and `.nx-integrity-why` (reasons, the deduction in red) |
| `.nx-events` (`__sum`, `__filter`) + `.nx-timeline` (`__item`, `__head`) | One attempt's flags and browser events, newest first, a count badge per kind and a stripe in the event's tone (`--tone`). Rendered by `js/attempt_events.js` (`NetraEvents.render`) with `textContent` |
| `.nx-evidence` | Evidence photos in the timeline, capped at 180 px high |
| `.nx-review-decision` | The valid / invalidate block in the review dialog |
| `.nx-live-bar` (`__note`) | Live console toolbar: filters, broadcast, a note on the right |
| `.nx-live-grid` / `.nx-live-tile` | One tile per student: `__shot` (4:3 snapshot or `__noshot`), `__paused` chip, `__who`, `__facts` (`<dl>`), `__bar`, `__integrity`, `__last`, `__actions`. `.is-medium` amber border, `.is-low` red, `.is-offline` dims the snapshot |
| `.nx-live-dot` (`.is-on` / `.is-off`) | Online state; offline pulses red |
| `.nx-idcard-dialog` (`__img`, `__state`, `__why`) | ID-card photo on the live console with Approve / Reject (built by `live_console.js` on `.nx-dialog`) |
| `.nx-mark-layout`, `.nx-mark-nav`, `.nx-mark-list`, `.nx-mark-item` (`.is-pending`), `.nx-mark-points`, `.nx-mark-feedback` | Marking written answers: question list on the left (sticky, `aria-current="page"`), answers with points and feedback on the right; one column below 900 px |

### SQL and Python questions, Practical exams

| Component | Use |
|---|---|
| `.nx-sqlt` (`__cap`, `__scroll`, `__table`, `__foot`), `.nx-sqlt-list` | A result or sample table: mono, sticky header, NULL in italics (`td.is-null`), scrolls inside 260 px. Shared by the editor and the exam page |
| `.nx-sqlq` | The 4-step question editor, used by both SQL and Python editors: `__steps` (four step buttons, `aria-current="step"`, `.is-done`; `__n` the step number), `__layout` (main + 300 px sticky `__summary` with `__facts`), `__modes` (`aria-pressed` cards), `__cases` / `__case` (test cases), `__check` + `__trial` (run the correct answer and a trial one), `__verdict.is-ok/.is-bad`, `__errors`, `__nav`. One column below 1100 px; step labels hide on phones |
| `.nx-sqlq__shared` (`-on`, `-off`), `.nx-sqlq__own` | A question on a practical's shared database, or with its own tables |
| `.nx-code-input` | Monospace textarea for code: no wrapping, scrolls sideways |
| `.nx-btn.is-busy` | A button while its request runs |
| `.nx-sql-cases` (`.is-ok`, `.is-bad`) | Pass/fail per test case in a question list |
| `.nx-prx-list` / `.nx-prx-card` | Practical exams as cards: icon, title, facts, links in the footer |
| `.nx-prx-newwrap` + `.nx-prx-how` | Short create form beside a sticky "how it works" list; `.nx-prx-presets` / `.nx-prx-radio` for the three proctoring presets (checked one highlighted with `:has()`) |
| `.nx-prx-tabs` (`--two`) + `.nx-prx-pane` | The workspace: `role="tablist"` buttons with a step number and a line of help; Database, Questions, Students & publish (two tabs for a Python practical, which has no database) |
| `.nx-prx-db` + `.nx-prx-side` / `.nx-prx-preview` | Database tab: editor beside a sticky preview of the tables |
| `.nx-prx-qs` / `.nx-prx-q` (`__num`, `__body`, `__tags`, `__sol`, `__side`, `__pts`) | Questions tab: one row per question, the correct answer in a `<details>` |
| `.nx-prx-batches` / `.nx-prx-batch`, `.nx-prx-open`, `.nx-prx-key`, `.nx-prx-time`, `.nx-prx-delete` | Students & publish tab: batches to tick, open/closed switch, access key, timing, delete |

### Updates and sign-in

| Component | Use |
|---|---|
| `.nx-updates` (`__btn`, `__count`, `__panel`, `__head`, `__clear`, `__list`, `__item.is-unread`, `__empty`) | Updates at the foot of the sidebar for every role. The panel is moved to `<body>` and placed with `position: fixed`, because the sticky sidebar would clip it. Driven by `js/ds/updates.js`; text set with `textContent` |
| `.nx-dot` (`--success`, `--danger`, `--info`) | The coloured dot of one update (green done, red auto-submitted or invalidated, blue information) |
| `.nx-pop` (`.is-leaving`) | The short popup when a new update arrives; no animation with reduced motion |
| `.nx-auth__content--login` + `.nx-login` (`__form`, `__cam`, `__stage`, `__idle`, `__prompt`, `__steps`, `__cancel`) | Sign-in page on one screen: brand rail, form, and camera with instructions side by side; the camera picture is never taller than 46% of the screen. Stacks below 1180 px; the rail hides below 900 px |
| `.nx-login__cam.is-scanning`, `.nx-face-scan`, `body.nx-face-scanning` | While a face scan runs, the camera panel moves to the top middle of the screen, under the webcam, and the rest of the page is dimmed |

### Exam runtime

`student/take_exam.html` keeps its proctoring, timer and autosave script
inline, and that script toggles the exam's own class names (`qn-ans`,
`opt-selected`, `timer-box.crit`, `toast-item.tw` …). Those names are styled
in `exam.css` on tokens; the old `--exam-*` variables are aliases for
semantic tokens. Rules for changing it:

- Keep every element ID: the script and `tests/test_design_system.py` rely on them.
- Text from the server or the OS (toasts, the activity log, device names)
  is set with `textContent`, never `innerHTML`.
- Canvas drawing reads colours from tokens with `examColour('--success')`.
- No emoji; use Bootstrap Icons.

Parts of the exam page:

| Part | Classes / IDs | Notes |
|---|---|---|
| Pre-exam check | `#syscheck-overlay`, `.sc-layout`, `.sc-top`, `.sc-col` (`.sc-col-title`, `.sc-col-n`) | One screen, no scrolling: a header, then three equal columns — 1 camera and microphone, 2 device and connection, 3 identity and exam monitoring. On a phone each card takes the height it needs |
| ID card | `.sc-idcard-btn`, `.idcard-panel` (`__stage`, `__frame`, `__count`, `__tips`, `__take`, `__cancel`) | Panel at the top middle, under the webcam, with a dashed card outline beside the face (`js/pages/exam_id_card.js`) |
| Instructions | `.instr-consent`, `#btnBegin` | *Begin* stays disabled until the consent box is ticked |
| Three columns | `.exam-3col`; `--exam-panel-w` 264 px, `--exam-cam-w` 300 px, `--exam-bar-h` 60 px | From 1200 px: question list, the question, and the camera column (`#cam-widget` docked, sticky) with proctoring status and the warnings list. Below that the camera floats as a 236 px widget, and on phones shrinks to a thumbnail |
| Warnings | `.cam-warns`, `.cam-warn` (`.is-bad`, `.is-new`) | Kept for the whole exam (toasts fade); amber, or red for serious ones |
| Connection banner | `#net-bar` (`.is-down`) | Top centre; says answers are kept and will be resent; never blocks clicks elsewhere |
| SQL answer | `.sql-answer`, `.sql-tables`, `.sql-editor`, `.sql-run`, `.sql-out`, `.sql-verdict` (`.is-ok`, `.is-bad`, `.is-error`, `.is-info`) | From 1280 px the tables sit on the left (sticky) and the editor and its result on the right; the question gets up to 1240 px |
| Python answer | `.py-answer`, `.py-io` (`__box`, `__cap`), `.py-pre` (`--error`), `.py-editor` | Sample input and output beside the editor from 1280 px |
| Written answer | `.written-answer`, `.wa-input` (`.wa-long`), `.wa-meta` | Short and long text answers; `.wa-long` is at least 180 px high; `.wa-meta` is the line under the box |

---

## Layout

- The sidebar holds navigation for the signed-in role; the current page is
  marked with `aria-current="page"`. Add new destinations in
  `partials/sidebar.html`.
- Pages fill `{% block content %}`; the top bar shows `{% block topbar_title %}`.
- `.nx-grid-stats` (4 → 2 columns), `.nx-grid-main` (content + 360 px side
  column, stacked below 1180 px), `.nx-stack` for vertical groups.
- Below 1024 px the sidebar becomes a drawer opened from the top bar.

---

## Motion

- Hover and press: 120 ms. Menus and toasts: 180 ms. Drawer and entrance: 260 ms.
- Page sections rise in once, staggered with `class="nx-enter" style="--i: N"`.
- `prefers-reduced-motion` turns all of it off.
- No motion near exam question text.

---

## Redesigning the next page

1. Switch the template to `{% extends "layouts/app.html" %}` and fill
   `title`, `topbar_title` and `content`.
2. Build it from the macros and `nx-` classes. Add a component to
   `components.css` (and a macro, if it takes parameters) only when an
   existing one doesn't fit.
3. Move page JavaScript into `static/js/pages/<page>.js`; pass URLs through
   `data-` attributes.
4. Keep every existing route, form field, endpoint and element ID that
   scripts or tests rely on.
5. Add the template and its script to `REDESIGNED` in
   `tests/test_design_system.py`, and add tests for the page's states.
6. Check desktop, tablet and phone widths in both themes, then run the full
   suite.

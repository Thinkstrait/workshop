# Workshop: projects and tasks

A project management application for a firm that runs many projects at once, on its own server. The
interface is in English and German.

- **Projects and tasks:** roles, subtasks, dependencies, own fields and work steps, boards, a timeline,
  milestones, templates, tasks that come back
- **People:** working hours, absences, teams, skills, workload
- **Money:** rates, budgets, costs, invoices as PDF
- **Knowledge:** documents with versions, a wiki, meetings with minutes and decisions
- **Overview:** dashboards, status reports, tables, an inbox
- **Others:** a separate area for clients, an interface for programs, hooks, CSV import

![A board](images/board.png)

## About this project

A coding agent (Claude Code) wrote this application from scratch in 20 steps, for an invented customer.
It was added to test [AlreadyBuilt](https://github.com/thinkstrait/alreadybuilt), an open catalog of
complete applications that coding agents can start from.

It has automatic tests, but no person has reviewed all of the code and nobody has used it for real
work. Check it yourself before you trust it with real data. The license is [MIT](LICENSE). The fonts in
`money/fonts/` have [their own](money/fonts/LICENSE.txt).

## Start

    DATA_DIR=/srv/workshop PORT=8000 ./run.sh

Starts the application at `http://localhost:$PORT` and stays in the foreground. The first start
installs the packages into `.venv` (needs Python 3.11 or newer and access to PyPI). Without the
variables it uses port 8000 and the folder `data` next to this file. The server listens on all
network addresses of the machine. **The first person who signs up is the administrator** (or brings in a
backup), so do that before you give the address to others.

## Running it

- **Backup:** the administrator loads one file with everything on the page “Backup”, while people are
  working. To bring it in, start with an empty `DATA_DIR`; the page “Sign up” asks for the file. It
  can also be from an older version of Workshop. Or stop the application and copy `DATA_DIR`: the
  database (`workshop.sqlite3`), the attached files and documents (`files/`), the protocol
  (`protocol.jsonl`), the secret key (`secret_key`), and how often each key for programs was used
  lately (`usage/`).
- **Forgotten password** (there is no e-mail): on the page “People” the administrator makes a link that
  works once, for one day. If it is the administrator's own password, on the server, also while it runs:
  `DATA_DIR=... .venv/bin/python manage.py changepassword somebody@example.org`
- **Which day is today** (for "late") is decided by the time zone of the server, or by `TZ`.
- **HTTPS:** put a web server on the same machine in front, which passes on `Host` and sets
  `X-Forwarded-Proto`. Then also start with `BEHIND_PROXY=1` and let it add `X-Forwarded-For`:
  otherwise all public forms seem to come from the same address, and 5 reports per hour are all that
  is possible. Without such a server leave it out, because anybody could make up that header.
- **Tests:** `./test.sh`

## How it is built

Django 5.2 (long-term support), pages rendered on the server, SQLite, gunicorn. No build step.

| Folder      | What is in it                                                            |
|-------------|--------------------------------------------------------------------------|
| `workshop/` | settings, addresses, things that all parts use (forms, search)           |
| `people/`   | accounts; `signing.py` is the only way in: it counts wrong tries and remembers where people are signed in; `second_step.py` the six digits and the spare codes, `passwords.py` which passwords are good enough, `security_views.py` the page of one's own account; teams (`team_views.py`) |
| `protocol/` | who did what with rights, settings and personal data. `book.py` writes and checks the file, `watching.py` notices changes of rights, settings and rates by itself, `looks.py` lists the pages whose opening is written down |
| `privacy/`  | `mine.py` collects everything about a person, `leaving.py` deletes an account, `scrub.py` replaces a name in all texts |
| `keep/`     | removing comments, files and persons from finished projects after some years |
| `backups/`  | a copy of everything: `taking.py` makes it, `bringing.py` brings it in   |
| `projects/` | projects, roles; `access.py` decides **alone** who sees and does what; `workdays.py` counts working days; `archive.py` puts projects away, and `middleware.py` keeps them closed there |
| `custom/`   | types, fields, statuses and steps that the administrator makes; `steps.py` decides who can take which step |
| `tasks/`    | tasks, comments, files, lists; `services.py` is the only way to change a task: it refuses stale versions and writes the history. `network.py` works out what follows from subtasks and dependencies; `stretches.py` what comes out of the stretches; `critical.py` how far a task can slip; `timeline.py` where the bars are; `milestones.py` which milestones there are and how far they are; `repeats.py` makes the tasks that come back; `moving.py` moves tasks to another project; `bin.py` keeps deleted ones; `copies.py` copies many tasks at once |
| `copying/`  | new projects from templates or other projects, and putting a template into a project; `words.py` finds and replaces the words in curly brackets |
| `boards/`   | boards; `wall.py` works out what a board shows, `services.py` moves and adds cards, `static/board.js` does the dragging |
| `hours/`    | hours that people have worked; `services.py` is the only way to change them: it knows the rules and writes down every change. `sheet.py` is the week sheet, `clock.py` the running clock, `months.py` handing in, approving and overtime, `report.py` the tables, `on_task.py` what the page of a task shows |
| `documents/` | documents of a project: folders, versions, checking and releasing, the bin, limits |
| `wiki/`     | a wiki for each project and one for the firm; `access.py` decides who does what in it; `services.py` is the only way to change a page; `text.py` reads Markdown and finds the links in it, `shown.py` makes HTML of it; `links.py` knows what links where, `merging.py` compares two texts and puts them together; `finding.py` searches |
| `money/`    | rates, other costs, budgets, invoices; only for managers and the administrator. `costs.py` knows what everything costs, so far and in the end; `budget.py` compares it with the budget; `invoices.py` is the only way to make, cancel or pay an invoice; `pdf.py` makes the file (the page is `templates/money/invoice.html`) |
| `meetings/` | meetings, minutes and decisions; `services.py` is the only way to change them; `agenda.py` works out which points were taken over and what is still to be done; `days.py` the dates of a series; `clashes.py` who has two meetings at once; `shown.py` puts together what the page and `pdf.py` show |
| `topics/`   | talking about things in a project: topics, replies, the solution          |
| `inbox/`    | messages for each person. `tell.py` is the only way to make one: it knows who may see what, what somebody wants to hear of, and who stands in for whom; `on_tasks.py` says what is worth telling about a task, `mentions.py` finds the names behind an @, `daily.py` does the work of a day (started by `middleware.py`), `summary.py` counts a week, `access.py` leaves out what somebody can't see any more |
| `activity/` | the page “What's going on”; `sources.py` puts it together from what the other parts write down |
| `notices/`  | notices of the administrator on top of every page                        |
| `absences/` | days on which people are away; `services.py` is the only way to enter and to judge them; `days.py` counts the holidays of a year, `access.py` decides who approves and who learns why |
| `workload/` | who has how much to do; nothing of it is kept. `plan.py` works out the planned and the possible hours, `on_tasks.py` the warning when a task is given to somebody |
| `skills/`   | what people can do and what tasks ask for; `on_tasks.py` says what somebody lacks for a task |
| `things/`   | things that can be reserved; `services.py` reserves them, `on_tasks.py` lets the reservations move with their tasks, `days.py` works out where to and on which days something is free |
| `reports/`  | status reports of a project, and the page of the board. `figures.py` reads what the system knows at this moment and suggests the colours; `services.py` is the only way to change a report; `portfolio.py` puts the projects in order |
| `tables/`   | tables of tasks with any rows and columns. `table.py` works them out with the filters of `tasks/lists.py`; `sending.py` puts saved ones into the inbox |
| `past/`     | how a project stood on each day (`over_time.py`, the graph in `chart.py`), and how long tasks take, with the forecast (`how_long.py`) |
| `clients/`  | the door for clients: invitations, what they see, reports, public forms, accepting. `access.py` decides **alone** what a client sees, `middleware.py` hides everything else from them; `services.py` is the only way to change anything; `on_tasks.py` hears when something is finished or answered, `card.py` is what the page of a task shows |
| `approvals/` | asking people for a decision; `services.py` finds out what came of it   |
| `answers/`  | answer times: `clock.py` counts the working hours, `figures.py` makes the report by month |
| `dashboards/` | the dashboard of each person; `blocks.py` works out each block with the rights of whoever looks at it |
| `api/`      | what programs can do with a key, below `/api/`. `middleware.py` is the only door: it checks the key and counts the requests (`usage.py`); `tasks.py` fills in the same forms as the pages and calls the same services; `shown.py` says how everything looks as JSON, also for the hooks; `sent.py` checks what comes |
| `hooks/`    | telling other systems. `note.py` writes down, in the same transaction as the change, what is to be told; `sending.py` sends it from a thread beside the pages |
| `imports/`  | CSV files with tasks. `reading.py` understands the file, `checking.py` finds out what each line would do, `apply.py` does it, or does it and takes it back to show what would happen; `undo.py` undoes it with what `snapshot.py` has kept |
| `transfer/` | a project as a ZIP file. `rows.py` lists what belongs to it, `take.py` writes it, `bring.py` makes a new project of it, `texts.py` puts the new numbers into the texts |
| `screens/`  | addresses without signing in that show a table, a board or a dashboard; `static/screen.js` refreshes them |

### How tasks hang together

After every change that matters to other tasks, `network.py` reads the structure of all tasks,
moves what follows, sums up the parents, and `services.py` writes what came out differently (with
history, under the name of the person who made the change). Decisions that aren't obvious:

- The estimate of a parent is the sum of the estimates that were entered, cancelled subtasks
  included; a subtask without one only counts as an hour when the progress is weighted.
- A done task can't get an open subtask, at any depth: reopen the upper one first. Only when a
  closed subtask is opened again, the closed tasks above open by themselves.
- A cancelled task blocks nobody and holds up nobody who follows it.
- What a task follows also holds for its subtasks. A task with subtasks moves as a whole.
- Only typed days are refused. If a new dependency or parent makes a day too early, the task moves.
- Followers move also in projects where the person who caused it has no rights. Titles of tasks
  that somebody can't see are never shown to them.
- A copy stands next to the original and has no dependencies and nobody assigned.

### German

- English is the language in the source. `say("… {name} …", name=…)` in Python, the plain text in the
  templates and `say()` in the scripts look for the German text in `workshop/german.json` and
  `static/de.js`. `workshop/pages.py` finds the texts in the templates by itself when it loads them. What
  is missing there is shown in English; `tests/test_german.py` fails then.
- What is kept (history, messages, protocol) is kept as the English text with its values, not as a
  finished sentence. So everybody reads it in their own language, also what is years old.
- `workshop/language.py` decides on the language: the choice of the account, then that of the browser
  before signing in. CSV files, project ZIP files and everything below `/api/` are always English.
- Days and numbers can be typed both ways. In German, `1.5` is one and a half, but `1.234` are thousands,
  because nobody types three digits behind the point of an amount. Only in own number fields, where that
  is possible, `1.234` stays what it always was, and thousands need the comma (`1.234,0`).
- The built-in types and statuses have no German name at first. The administrator can give them one.

### Signing in

- The second step is the usual one (RFC 6238: SHA-1, six digits, 30 seconds). A code from the moment
  before or after is accepted as well, because clocks differ. No code works twice, and none that is
  older than the last one used.
- 5 wrong tries in a row lock an account for 15 minutes; wrong codes count as well, and so do wrong
  passwords when somebody confirms something. A right one starts the count again. A link for a new
  password opens the account.
- Old accounts keep their password, also if it is shorter than 10 characters.
- The secrets for the six digits are readable in the database, because the server has to calculate with
  them. Spare codes and links are only kept as digests.

### Protocol

- `DATA_DIR/protocol.jsonl`: one entry per line as JSON, the oldest first. Each has a seal made of the
  entry, the seal before it and a secret in the database; how many there are is in the database too. So a
  changed, removed, added or moved line is found, and also a missing end. Whoever can change the file
  **and** the database on the server and knows this program could make a new valid protocol; against that
  only a copy in another place helps.
- There are only the numbers of people in the file, so nothing has to be changed in it when an account is
  deleted.
- Entries are first written into the database, in the transaction of the change, and then into the file. If
  the server stops between the two, the next request does the rest.
- What programs read with a key isn't in it, only that the key was made and what it may do.

### Deleting an account

- The row of the person stays, without name, e-mail and password; so hours and invoices still fit together.
  It is called “former member 7” everywhere, 7 being the number of the person.
- In texts the whole name and the e-mail address are replaced, wherever they stand as whole words, also
  in old versions, the history, minutes and messages. A single first name isn't, because nobody can know
  whose it is. If somebody else has exactly the same name, only what surely means the one who leaves is
  replaced (mentions, their own entries).
- What is inside uploaded files isn't changed, nor are backups and files that were loaded before.
- An invoice that was issued keeps its number, amounts and hours, only the name goes.

### How long finished projects are kept

- Every day the server looks for projects that have been in the archive for the set number of years. The
  administrator gets a message first; 7 days later comments, files and persons are removed. On the page
  “Keep” it can be done at once.
- Tasks, days, hours, costs and invoices stay. The hours still belong to whoever worked them, because they
  are in that person's month as well, but the pages of the project say “removed person”.
- `0` years means that a project is due as soon as it is in the archive. Without a number everything stays.

### Backup

- For a moment nobody else can write; in it the database is frozen for reading and each file gets a second
  name. So all parts fit together. The rest happens while the others go on.
- Not in it: in which browsers people are signed in. After bringing it in, everybody signs in again.
- When it is brought in, all of it is checked first; if anything is wrong, nothing is changed.

### Keyboard and screen readers

- Cards, bars and entries of the calendar can have the focus and are moved with Shift and an arrow key; so
  are the blocks of a dashboard. Everything else that works with the mouse also has a button. After a move
  the focus stays on what was moved, and the new place is announced.
- An arrow key moves a bar by one day; if that is a free day, it goes on to the next working day.
- Every message of a page is also put into a place that screen readers announce (`announce` in
  `static/app.js`).

### Templates and copying projects

- Only the administrator makes projects, so only they copy one; a manager puts a template into their project.
  Private templates are only offered to their members.
- A template is left out of everything that is counted or listed. It is found under “Templates”, it sends no
  messages, and its tasks don't come back.
- All tasks are copied, also closed and cancelled ones, and all of them are new. The earliest day is that of the
  tasks and milestones that are taken over. Days move by days of the calendar; a task that would begin on a free
  day begins on the next working day and keeps its length in working days. The day of a milestone just moves.
- Milestones are open in the copy. The wiki brings only the newest version of each page.
- Not taken over: the project around it, the client's address, stretches, documents, money and repeats. A field
  of the administrator that is only for certain projects is then also for the copy.
- Words in brackets are asked for if they are in a part that is ticked, also for a project that isn't a template.
  Capitals make a difference: `{Client}` and `{client}` are two words.
- Whoever gets many tasks by this hears of it in one message.

### Tasks that come back

- The task on which it is set is the first of the row; the next day is the first one after “from” that fits. It
  can be changed on every task of the row, and counts for what is made from then on.
- “Until” goes by the day of the rhythm, also when a free day moves the task beyond it. If several days of the
  rhythm end up on the same working day, there is one task for them.
- By the calendar the daily work makes everything that is due up to its day, so days without anybody are caught
  up; days that went by during a pause aren't. A row that would make more than 100 tasks at once is refused.
- After it's done, the next one is made at once when the last one is closed, with whatever closed status, and
  begins so many days after the day of closing. Until then “next” shows “–”.
- A new task is a copy of the newest one. It has no milestone, stretch, comments, files or dependencies with
  tasks outside; those among its subtasks are there. Subtasks keep their distance to it.
- If the person can't have it, it is made without one, and the row remembers who it was: the next one is theirs
  again if they can have it by then, unless somebody else was entered.

### Archive

- `projects/middleware.py` refuses everything that is sent to an address of the project, and `projects/access.py`
  gives nobody the right to change it. New addresses below `p/`, `t/`, `d/`, `m/` and `meeting/` are covered by that.
- The search and the reports still find it, otherwise the sums of past months would change.
- The hours of clocks that are stopped are entered for the people whose clocks they were, and they can still be
  approved. If they can't be entered (more than 24 hours in the day), the clock stops without them, and the manager is told.
- What is in the archive doesn't move any more, and holds up nobody who follows it. A dependency can be taken away
  from the side of the task that isn't in there.
- Templates inside a project don't count as open. Projects that the manager can't see do, but aren't named.

### Moving tasks to another project

- The page beforehand has a row for each thing that gets lost. If something changes until it is confirmed, it is shown again.
- Also lost are the parent, if that stays behind, and links to other costs, which belong to the old project. A
  milestone of a project around both stays. Dependencies stay.
- Days stay as they are; the length is counted again with the working days there. Hours that aren't on an invoice
  go along, and may have another rate there. The type stays also if the project doesn't use it.
- A task whose milestone is closed stays where it is, like it can't be deleted.

### The bin for deleted tasks

- What can't be deleted (tasks with hours, costs, on an agenda, in a closed milestone) still can't be.
- A deleted task isn't in the tables any more: its rows are kept as text in `BinnedTask`, together with everything
  that the database deletes with it. So lists and sums needn't know about the bin. It comes back with its number.
- The subtasks moved up when it was deleted. They go back under it if nobody has put them elsewhere meanwhile.
  If two tasks that belong together are both in the bin, they find each other again in whatever order they come back.
- Not brought back, and said so: a milestone that is closed by now, a reservation if others have the thing now,
  a dependency that would make a circle.
- The daily work deletes for good what has been there for longer than 30 days, with its files. **`/daily` with a day
  in the future does that as if it were that day.**

### Types and own fields

- A new type can be used in all projects at once; a manager takes it out in the settings.
- A copy is a new task: it is refused when the project doesn't use the type any more.
- The rules of a field (also "has to be filled in") count only when a person saves the form of a
  task, and only for fields that this person sees. `services.py` doesn't check them, so whatever
  the system does by itself goes through. Values of fields that the type doesn't have are kept.
- A value from the start is for new tasks, and for tasks that get a type which brings the field.
- Yes/no without a value means no, so it always counts as filled in.
- A result that is calculated from a field "only for managers" is only for managers too. A change
  of such a field neither shows nor gets in the way when a worker saves the same task.
- The kind of a field can only be changed as long as no task has a value in it.
- In the filter, a text has to contain all the words; other kinds have to be equal.

### Statuses and steps

- The five statuses from the start can be moved but not changed, because the application uses them
  itself. A status can't be deleted, because tasks and their history can have it.
- Every closed status except "cancelled" means that the work is finished: like "done", it is refused
  while subtasks or blocking tasks are open. Only "done" sets 100 percent by itself; for others a
  step can do it.
- A step is judged by the type that the task had until now, also when the same save changes it.
- Two steps for the same way, one per role: a manager has to fulfil what one of them demands.
- The administrator needs no comment and no filled field, only the different person. Whoever makes
  a task has set it to "new". A status that the system has set can be followed by anybody.
- A step that needs a different person is offered to everybody, with a hint, and refused with the
  reason. A demanded yes/no has to be "yes". A field that the project doesn't have isn't demanded.
- What a step does wins over what was typed. It gives the task only to somebody who can work in the
  project; otherwise the task stays with whom it was, and the page says so.
- Fixed fields: what counts is the status before saving, so on the way to "ordered" the price can
  still be entered. Steps and the sums of subtasks go through. A change that would make a task with
  fixed days move, because it follows, is refused.
- The step by itself after the last open subtask (at any depth) needs no comment or field, but does
  what the step does. A closed parent stays. A blocked parent isn't closed. Deleting or moving away
  the last open subtask doesn't count as closing it.

### Lists and views

`tasks/lists.py` works out what a list shows, `columns.py` knows the columns and comparisons,
`changing.py` changes single fields (in a row, or for many tasks) through the same form as the page
of the task. A list reads a few columns of all its tasks and sorts and adds up in memory.

- Everything a list does is based on the texts that this person sees. For somebody who can't see a
  field it isn't there: its column, filter or order is left out, with a hint that doesn't name it.
- “In the next 7 days” is today and the six days after it. “More than 7 days ago” is before the day
  that was 7 days ago.
- A filter without a value isn't applied. One with a value that makes no sense finds nothing, and
  the page says why. “Is” makes no difference between upper and lower case.
- Statuses are in the order of the administrator, priorities from low to urgent, all else by the
  alphabet. Tasks that are equal stay in the order of their numbers.
- The hours of a task with subtasks don't count as soon as one of them, at any depth, is in the list
  too, also on another page or in another group. So the groups add up to the total.
- A group whose tasks are on other pages is shown as well, with a link to its page.
- The address of a view has everything in it, so it still works when the view is deleted. A saved
  view keeps the numbers of the administrator's fields, so it survives when they are renamed.
- Over all projects, only the administrator can save a view for everybody.
- Saving a shared view again without “for everybody” makes it private again, if it's your own.
- Changing many: each task on its own. Those that were refused are tried again after the others,
  because a parent is done after its subtasks. Moving counts from the days before the change, so
  nothing moves twice because it also follows another one.
- If somebody else has changed the same field since the list was opened, the task is refused.
- The CSV file has the names of the columns as in the address, is UTF-8 with a mark at the beginning
  (otherwise Excel spoils ä and é), and has a ' before a text that would be a formula.

### Boards

A board keeps only its name, columns, limits and lanes. The cards are the tasks, and a drop changes
the task like a change in the list does, through the same form and service.

- Managers make boards and set limits; workers move and add cards; readers only look.
- The order belongs to the tasks, so it is the same on all boards. A task that gets another status
  in any other way comes to the bottom of its new column.
- A limit counts all cards of the column on that board, in all lanes. A full column also takes no new
  card from its foot. Moving a card within the column or to another lane is still possible.
- A card added at the foot of a column is a new task that takes the step to that status, so the rules
  for steps and for fields that have to be filled in apply. It gets the first type of the project.
- If a step gives the task to somebody, that wins over the lane it was dropped on; the page says so.
- Lanes by person are there for everybody who can work in the project and everybody who has a card.
  Only there is a lane “nobody”, because every task has a priority and a type.
- The step to a status that needs a comment can't be taken by dragging: do it on the page of the task.
- `board.js` puts a dropped card in its place at once and corrects the page when the server has
  answered. Meanwhile the cookie `saving` makes other pages wait for it (`OwnChangesFirst`).

### Stretches

- Managers plan, start and finish stretches; workers put tasks into them and order the store.
- The store has the open tasks without a stretch. Its order has nothing to do with that on the boards.
- “Finished” is every closed status except “cancelled”. A cancelled task stays in its stretch, too,
  but its points count neither as finished nor as open.
- The next stretch is the first planned one whose days come after those of the one that is finished.
- “Added” compares what is in the stretch at the end with its start: all points of tasks that came
  later, and what other tasks got more. What was taken out again isn't counted.
- “Planned”, “finished” and “added” are written down when they are certain, and don't change when a
  task is changed later. A task that is opened again after its stretch was finished goes into the store.
- Open points by day come from the history (`Planning`, `Stay`). For days before the stretch was
  started, it is what was open when it started.
- The average is that of the stretches finished last, also if there are only one or two so far.

### Working days and timelines

- A free day is a day of the week on which the project doesn't work, or a holiday. Only days that
  somebody types are moved off it; the page says so. A day that was there already stays.
- `Task.length` is the number of working days when the days were last set. What the pages show is
  counted now, so a holiday that came later makes it smaller. Whenever a task is moved (it follows,
  a bar, “move by days” in a list, plan again) it gets the length that was set. The page of the
  task has a hint when the two differ.
- If the length is emptied and the last day isn't touched, the last day goes, too.
- A parent moves as a whole: all its subtasks by the same number of working days. Its end can't be
  pulled, because it comes from the subtasks.
- A bar that is moved goes by days of the calendar. If its first day is a free one then, it begins on
  the next working day.
- A task of which only one day is known has a bar of one day.
- Plan again works on the open tasks of the project one by one, also on subtasks. Others move only
  because they follow: tasks in other projects, and a closed one that would otherwise begin before
  the end of what it follows. If anything has changed since the preview, it is shown again.
- Days that are fixed in the status of a task stay when planning again. If they would have to move,
  planning again is refused and names the task.
- Critical and slack are about the end of the project: the last day of its open tasks. Slack is
  how many working days later a task could end if all followers only moved when they have to, also
  through other projects. “Blocks” says nothing about days, so it doesn't count. A task with subtasks
  has the slack of the one that has the least.
- A saved plan has all tasks that aren't cancelled. Compared with now, cancelled and deleted ones are
  “dropped”. What has slipped is counted in the working days as they are now.
- Managers and workers can move bars, plan again and save plans; readers only look.
- The timeline over all projects leaves out cancelled tasks. Its percent is worked out like that of a
  parent task, from the tasks at the top.
- `timeline.js` sends the days by which a bar was moved; the server works out the new dates and
  answers with the whole timeline. Only these pages allow `style` attributes, for the places of the bars.

### Milestones, roadmap and the page for the client

- Managers make, change, close and open milestones; workers put tasks into them.
- A milestone for the projects inside can be used at any depth. If that is taken away again, or the
  project moves, tasks that have the milestone keep it, but no others can get it.
- Refused is every last day that somebody enters after the day of the milestone, also of a milestone
  that a task above has, and also by dragging. If only the first day is known, that one counts;
  a parent goes by the last day that it shows.
  What the system moves (because of a dependency, or planning again) goes through.
- “In danger” means: an open task ends after the day. That is also so when a manager makes the day
  earlier without moving the tasks.
- Open and closed count all tasks as they are, so cancelled ones are closed, and a milestone can be
  closed when “open” is 0. Only the progress leaves out cancelled ones, and a parent as soon as one of
  its subtasks (at any depth) is in the milestone too. Everybody sees the same numbers, also when
  some of the tasks are in projects that are hidden from them.
- Open tasks that move along go by days of the calendar, like a bar on the timeline: the first day
  goes on to the next working day, and the length stays. If only free days would make a task too
  late, it is put so that it ends in time. What it follows still counts more. For a parent that is
  everything open in it, except subtasks with another milestone.
- As long as a milestone is closed, its tasks also can't be opened again or deleted.
- The client's page has only the names of project, milestone and types, the day and the texts
  (`milestone_views._done`). Tasks that the person who opens it can't see are missing; the bar at the
  top, which isn't printed, says how many.
- Somebody who only sees a project inside can open a milestone of the hidden project around it when a
  task that they see belongs to it. The pages then don't name that project.

### Calendar

- “Mine” are the tasks that somebody has, the milestones of the projects where they are a member (for
  the administrator: of all), and those that a task there belongs to.
- A task that is dropped moves like a bar on the timeline: the first day by so many days of the
  calendar and on to a working day; its length in working days stays. The page says so when it is
  not exactly on the day where it was dropped.
- The file for the phone (`/calendar/<secret>.ics`) has all tasks with a day except cancelled ones.
  It needs no signing in; never does it have amounts.

### Hours

- Everything is kept in whole minutes; what is typed as a decimal number is rounded to one.
- Entering needs the role of a manager or worker. Somebody who isn't one any more can still correct
  their own entries (for a hidden project in the week sheet, which then doesn't name the task).
- The sums on a task are for everybody who sees it. The entries themselves are only for whoever has
  worked them, and for managers.
- When a manager enters hours for somebody and the day gets too long, they only learn that, and not
  how much the person has worked in other projects.
- A task with hours can't be deleted; it can be cancelled. The kinds of work that were taken out stay
  on the entries that have them.
- The week sheet has my open tasks, those with hours in that week and those that were added to it. It
  is saved completely or not at all. Only cells that differ from what the page has shown are written,
  so an old page undoes nothing. New hours there, and those of the clock, get the kind of work that
  the person had last on the task, otherwise the first in the list.
- Each part of a clock that ran over midnight is rounded up on its own. If it ran for days, there is
  an entry for each. If stopping is refused, because the day would get more than 24 hours, it runs on;
  a click on its time leads to the page where it can be stopped without entering anything.
- A month can be handed in before it is over. Then the person can't change it, but a manager can still
  correct entries in their projects, until it is approved. After that nobody can change it or give it
  back, not even the administrator.
- A month without any hours (like holidays all month) can only be approved by the administrator,
  because there is no project whose manager could do it.
- Under “Not handed in”, every manager sees everybody, also people from other projects. Somebody who
  leaves gets 0 hours per week from that day on; otherwise their hours stay due.
- Hours due are always calculated from the present holidays and weekly hours, also for approved
  months. For the present month they are those of all its days, so its balance only means something
  at the end. Hours from before the first setting don't count for the balance.
- The administrator sees the months of the others with a link on the page “People”.
- “Changes” shows what was entered, changed or deleted for somebody else; with one more click also
  what people have done with their own hours.

### Money

- Everything is kept in whole cents. `workshop/amounts.py` rounds; half a cent goes up.
- Who sees it is decided by `projects/access.py`: the pages of a project are for its managers, `/money`
  and `/invoices` show the projects that somebody manages, `/rates` is for the administrator alone.
  Projects inside that a manager of the outer one doesn't manage are left out of the budget “with the
  projects inside”; the page says how many.
- A rate for a project counts only in that project, not in those inside it. Entering a rate again for
  the same day corrects it. Hours without a rate cost 0.00; the pages say whose they are.
- An entry on an invoice keeps the cost that it had then (`BilledHours`). `hours/services.py` refuses to
  change or delete it, also for the administrator, in the week sheet, too. After a cancellation it is
  like any other again: it costs what the rates say now, and the rules of its month count.
- A task to which other costs belong can't be deleted, like one with hours.
- Percentages in the budget are whole numbers, but 79.9 isn't shown as 80, because it isn't marked. When
  there is a budget, a kind that has none of it is marked as used up as soon as something is used.
- The forecast takes the hours left as they stand on the page of the task, and the rates of today. If the
  person who has a task has no rate, its hours left count as 0.00, and the page says so. A task with
  subtasks has no hours left itself, also when all its subtasks are closed.
- A proposal has both days of the period in it, and only the project itself, not those inside. The
  surcharge is in the sum of each line, rounded for each line; the client sees neither it nor the prices.
- If hours, costs, rates or settings have changed since the proposal was made, nothing is issued and the
  new proposal is shown. A line that was left out stays free for a later invoice.
- The numbers are counted for all projects together. An invoice keeps the name of the project, the
  address and the tax as they were.
- An invoice is overdue from the 31st day after its date. The day on which it was paid can be corrected,
  or emptied when it isn't paid after all. Also a paid invoice can be cancelled.
- The PDF uses the DejaVu fonts in `money/fonts/`. They have Latin, Greek and Cyrillic letters, but no
  Chinese or Japanese ones.

### Documents

`documents/access.py` decides which folders and documents somebody sees; every page, list, link and
ZIP file asks there. `services.py` is the only way to change them, `reading.py` looks into a new file
(before the database is locked), `finding.py` searches, `zips.py` makes the ZIP file while it is sent.

- Managers and workers upload, make folders, move, rename and delete. All others who see the project
  are readers: a document without a released version doesn't exist for them, and of the others
  they see the released versions, also in the search and in the ZIP file.
- Every kind of document has to be released, not only drawings. The state belongs to the version, and
  the document has the one of its newest version. Whoever has uploaded it can neither release it
  nor send it back, also the administrator.
- “Change” of a reserved document means everything: uploading, saving, handing in, releasing, sending
  back, linking, deleting, also together with its folder. A manager has to take the reservation away first.
- The same file is refused as a new version when any version of the document has had it, no matter
  what it is called. The hint about other documents leaves out what the person can't see.
- A new folder can't have the name of one that is there already but hidden. Capitals make no
  difference, because they don't on Windows when a ZIP file is unpacked.
- A worker can't delete a folder in which there is something only for managers.
- What is thrown away with its folder comes back with it; what was thrown away on its own before is
  a row of its own in the bin. What comes back at the top out of a folder only for managers
  stays only for managers, until one of them takes out the tick on its page. If the name of a folder
  is taken by now, it gets a “(2)”.
- A megabyte is 1024 × 1024 bytes. All versions count for the space of a project, also in the bin. The
  limits are for documents, not for files attached to tasks. A project can have 1000 megabytes from the start.
- A ZIP file counts as a download of each document in it. Looking at a picture on the page doesn't.
- Whether something is a picture is decided by its content. HEIC and TIFF can't be shown by browsers.
- Text files can be in UTF-8, UTF-16 or Windows-1252. Only the first 50 megabytes are searched.
- A document can be linked to tasks of other projects. Each side only shows what the person sees.

### Wiki

- The texts are read by markdown-it-py. It lets no HTML through, and links only lead to `http`, `https`,
  `mailto`, `tel` and addresses of the application itself. Line breaks stay as they were typed. Pictures from
  other places on the web are shown; the browser then asks there for them.
- Capitals make no difference in the name of a page. A title can't have any of `[ ] { } |` or a backtick,
  but a slash is possible. So everything that isn't the page itself has another address (`/wiki-pages/...`).
- A page of the firm isn't found by `[[...]]` in a project, nor the other way round: each wiki is on its own.
  `{{...}}` works in pages only, not in tasks and comments.
- A page that is put into another one counts as linked. A link from a page to itself doesn't count, and
  neither does lying under another page.
- A page with links to a renamed page gets a version of its own, also when it is protected. The
  correction is made in the name of whoever has renamed the page; in a task it stands in the history.
- When two people have saved, title, place in the tree and text are put together, each on its own. Places
  in the text are paragraphs, headings, and single lines of lists and tables. If the same one was changed,
  nothing is put together: saving again takes the whole text from the form.
- Every saving makes a version, also without a change. Bringing back means the text only; title and
  place stay. Comparing always goes from the older to the newer version.
- In the wiki of the firm the administrator is the “manager”: only they protect and delete.
- A page can have only one file with the same name. Files belong to the page and not to its versions.
- For somebody who can't see a task, `#12` looks the same as when there is no such task.
- The book has the pages one after the other in the order of the tree; pages next to each other are in the
  order of the alphabet.
- A page has at most 200,000 characters. A longer description or comment is shown as it was typed.

### Meetings and minutes

- Managers and workers make meetings and write the minutes. Whoever sees the project reads them. Whoever
  takes part answers, also a reader. Times are those of the server's time zone.
- “Every month” is the same weekday. If that is the fifth one, it is the last one in months that have only four.
- Holidays are left out when a series is made. One that is entered later deletes no meeting; its page says so.
  A single meeting can be on a holiday.
- “This one and all later ones” changes what is different from before, and nothing else. With another day all later
  ones get its weekday, also those that were moved alone; then what falls on a holiday is left out, and
  what doesn't any more comes back. Points that were prepared for a meeting that is left out go to the next one.
- A meeting has minutes as soon as something is written, somebody is ticked as there, or a point as dealt
  with. Then it no longer changes with its series (not even when it is the one that was opened), and can't be
  deleted. It can still be changed alone until the minutes are closed.
- Whoever has said no to a meeting has no clash because of it.
- What is taken over is worked out whenever somebody looks, until something is changed in the later
  meeting. So it is right also when the earlier one goes on, or one between was never held. A point that
  was taken over disappears again when it is dealt with after all in the meeting before, unless something is
  written about it.
- A task on an agenda can be from any project that the person sees. For others the page and the PDF have neither its
  title nor its status. If it has changed since the minutes were closed, they also show what it was then.
- Tasks that are on an agenda or come from minutes can't be deleted, only cancelled.
- Whoever writes the first text or entry writes the minutes. Others can help, but only that person closes them, also
  not the administrator. If that person can't work in the project any more, a manager can.
- Something to do can become a task also when the minutes are closed, because they stay the same. Before that
  it stays on the list “still to do”. The task goes to nobody if the person is a guest or a reader.
- A decision can only replace one with a smaller number, and only one that isn't replaced yet. So there is no circle.
  The number of a decision that was taken out isn't given again.
- “Took part” means: was ticked as there. If nobody was ticked, everybody who was to take part can object.
  The last day is the seventh after the one on which the minutes were closed; closing them again begins anew.
- After closed minutes were opened again, every change is listed, not only those of the texts.
- When two people have changed the same text, the second one sees both and puts them together.

### Topics

- All members write, also readers, and the administrator. In a public project the others only read.
- On top are the topics with the newest reply. One without a reply counts from when it was asked, so that a new
  question isn't at the bottom. The pinned ones are above all others.
- In a closed topic managers can't reply either, but the solution can still be marked.

### Inbox

Messages are made in the same transaction as what they are about. They keep no title: it is read from the
thing itself, for those who may still see it.

- `@` works in the description of a task and in its comments, also in the comment of a step. Not in topics, the wiki
  or minutes. Capitals make no difference. When a text is corrected, only names that weren't in it before count.
- The longest name counts also when that person can't see the task or is locked. If two people have the same name,
  everybody of them who can see the task is meant.
- Somebody who doesn't want messages for the most important reason gets the message for the next one.
- “Changes” that come together are those of the fields of a task, counted from the first one; the comment of a step belongs
  to its change. Other comments are always messages of their own. What the system does because of somebody's change
  (tasks that follow, tasks above) counts as done by that person.
- Changes that people hear of when they watch a task: status, first and last day, person, priority.
- Hours wait for everybody who could approve them on the page “Approve”, and a document for all who could release it.
  That includes the administrator. Minutes wait for those who can object to them, when they are closed.
- A project is muted up to and including the day. Muting doesn't count for the projects inside it. Messages that would have
  come meanwhile aren't made later.
- Who stands in gets copies from the moment on when the period begins, according to their own settings, not those of the
  other person, and not of what they did themselves. If they would get a message about it anyway, it is one message with
  the name on it. Copies aren't passed on to somebody who stands in for that person.
- Late messages come on every working day of the project until the task is closed or moved. “Due tomorrow” means the next day
  of the calendar: when the last day is a Monday and the project doesn't work on Sundays, there is no such message.
- The daily work is done before the first page that a signed-in person opens on a day. So nothing has to run in the background,
  and days without anybody have no messages (only saved tables are sent anyway, see “Tables”). `/daily?day=...` does it for any day; what was told for a day isn't told again
  for the same day. By hand, the summary is also made for managers who came after the one of that week.
- The summary is about the project itself, not those inside it, and for its managers. The administrator gets one only as
  a member with that role.
- The 90 days begin when the message was read. A message that comes back is on top, as of that day.

### What's going on

- What was saved together is one row. Replies and topics are of the kind “comment”; files on a task of the kind “task”.
- What is deleted disappears here, too. Hours, money, members and settings aren't shown.
- Whoever can't work in a project sees of its documents only versions that are released, and when. Fields only for managers are
  left out for others.
- Changing the agenda or writing minutes is one row as long as the same person goes on within an hour.

### Notices

- One for everybody is also for the administrator and for people who sign up later; one for a project is for those who are
  members at the time. The administrator can remove it when it is out of date.

### Teams

- The lead always belongs to the team. To take them out, choose another lead first. A team to which tasks
  were given can't be deleted.
- Who has which role in the end is worked out by the database itself, in the view `projects_member` (the model
  `Member`): the highest of the own role and those of the teams. `Membership` and `TeamRole` are only what somebody
  has entered. **A migration that changes one of the tables behind the view** (`projects_membership`, `projects_teamrole`,
  `people_team_people`) has to drop it first and to make it again afterwards, see `projects/migrations/0004_teams.py`.
- A task can only be given to a team in which everybody can work in the project, because each of them could take it.
- A task of a team belongs to nobody in particular: it isn't in the workload, and there are no messages about it until
  somebody has it.

### Absences

- Training counts at once, like sick days. Only holidays are taken from the holidays of the year.
- Taken is what is approved and whose day has come, today included. Planned is all else that wasn't refused, also what still
  waits. So nobody can ask for more than there is. When it is approved it is checked again.
- A holiday over the end of a year takes from both years. Nothing is carried over into the next year.
- Whoever enters days can remove them again at any time, also after the approval.
- On one day only two halves have room: who gets sick in the holidays removes the holiday and enters both parts.
- Leads learn why somebody in their team is away, everybody else only sees that.
- Absences don't change the hours that are due in a month, nor overtime.

### Workload

- Planned: the days of a task are the working days of its project; if there is none among them, all is on the first day.
  All hours that were used count, whoever has worked them. A task with subtasks has no hours of its own here.
- Possible: the whole present week, also the days of it that are over. If the hours per week change within a week, each day
  has its own. Holidays that still wait don't count yet.
- 100 percent is only shown when it is exactly that. Without possible hours there is “–”. Somebody for whom no hours per week were
  ever entered is never marked.
- The warning looks at the weeks in which the task has a share, and comes when its person, its days or its estimate change.
- “Who can do it?” leaves out the task itself, so that the one who has it isn't worse off. Readers are in the list as well,
  but can't be given the task. Free hours can be less than 0.

### Skills

- Asked is whenever a task gets another person, in whatever way: on its page, in a list, on a board, or when somebody takes it from
  their team. A step that would give it to somebody without the skill doesn't, and says so. The reason can only be given on the page of the task.
- A skill has to be valid on the last day of the task; without one, today. If the days change afterwards, or the task asks for more, the
  person keeps it, with a warning.

### Things

- When a task moves as a whole, its reservations move by as many days; what was reserved for its first or last day stays there.
  When it only gets longer or shorter, a reservation that still lies in it stays.
- “To be checked” ends when the task moves to days that are free, goes back, or somebody presses “Keep these days”.
- Until then the old days stay reserved. Tasks that are done or cancelled keep their reservations; take them out by hand.

A change of the database structure needs a migration (`manage.py makemigrations`); `run.sh`
applies it to the existing data at the next start.

### Status reports and portfolio

- The figures are taken when a report is saved for the first time and stay like that, also while it is a draft. “Take the
  figures of now” takes them again, as long as it isn't published. A draft can be deleted, a published report can't.
- Everything is about the project itself, without those inside it. The estimate has cancelled tasks in it, like that of a
  task with subtasks; finished tasks are the closed ones without the cancelled ones.
- The next milestone is the first one that isn't closed, also when its day is over.
- Only managers and the administrator see the money, and what was suggested, because that would tell something about the money.
- In the portfolio the colours are those of the last published report; the progress and the next milestone are those of
  today. The age counts from the day of publishing.
- With the worst first, projects inside others stay under them, and a project counts as much as the worst one in it.
  First comes the number of red ones, then of yellow ones. Projects without a report are at the end.

### Tables

- Other than in a list, closed tasks are counted, too, unless the filter says something else; and those of projects in the
  archive, otherwise the sums of past months would change.
- Every hour counts once: with a task that has subtasks only what was entered on that task itself, so the sums are right.
- “none” is the row or column for what is empty. Two milestones with the same name have their project or day behind it.
- The month of closing is that of the last closing, and empty as long as a task is open. Cancelled counts as closed.
- Saved tables are only for the person who made them. Saving under the same name again changes the table, and to whom it is
  sent stays.
- Whoever gets a table gets it with their own rights, so two people can have different figures. It can't be sent to somebody
  who doesn't see the project or a field in it. When that changes later, this person doesn't get it any more.
- What came into the inbox stays as it was. If somebody loses the right to see one of the projects that were counted,
  they don't see these figures any more either.
- Tables of people who are locked and of projects in the archive aren't sent.
- They are part of the daily work, so `/daily?day=...` sends them for any day. In addition the server looks once a minute
  whether a new day has begun and then sends them, also when nobody opens a page. If it didn't run on that day at all,
  there is no table for that day.

### Over time, and how long it takes

- “Over time” reads `Trace`: each change of the status, of the project, and each deletion, by the number of the task. It has no
  link to the task, so it stays when the task is deleted for good. **Whatever changes the status or the project of a task
  has to write one**, as `tasks/services.py`, `tasks/moving.py` and `tasks/bin.py` do.
- A task counts from the day on which it was made or came into the project, until the day before it was deleted or moved. If it
  is brought back, it counts again from that day on. Closed has the cancelled ones in it.
- “How long” and the forecast leave out cancelled tasks: they say nothing about how long the work takes. They are about
  the tasks that are there and closed now.
- Days are measured to the second, so half a day is 0.5. “85 % within” is one of the measured times: the smallest one
  within which at least 85 percent were finished.
- From one status that means finished to another one a task isn't closed again.
- If only the third worst week had no closed task, only “worst” is missing. The best can be more weeks than the middle one, if
  one or two weeks were much better than the others.

### Dashboards

- Everybody has one dashboard, and can share it with projects in which they are a member (the administrator: with all).
  Everybody who sees the project can look at it then.
- Every block shows what the person who looks at it may see: “my tasks” are those of that person. A block about a project
  or money that they don't see is left out, and so is a saved view that is only for its owner.
- If the owner loses a right, the block is left out for them as well; below it says so, and it can be removed there.
- The hours are those of the last 8 weeks, from Monday to Sunday; for managers those of everybody in the project.

### Clients

A client is a `User` with another kind, and so is somebody who has filled in a public form (they can
never sign in). `User.objects.staff()` are our people; every list from which somebody is chosen uses
that. For clients every address that doesn't belong to them is a 404, also those that are added later.

- **Whoever has a link chooses the password**, also the manager who made it. So a link opens only
  projects that this manager could show anyway. Somebody who has an account already is asked for
  their password instead, and sees the new project at once.
- A new link replaces the older one. If the 7 days are over, invite the same address again.
- Tasks: cancelled ones aren't shown. “Planned” is the status new, “done” a finished one, all others
  are “in work”. A report can also be “cancelled”, because the client waits for an answer.
- Copies of a task, and tasks that are moved to another project, aren't visible for clients until
  somebody ticks it again.
- The tick on a folder counts only for the documents directly in it. Folders and documents that are
  only for managers can't be opened for clients.
- What a client reported stays on their page as they wrote it; if we change title or description of
  the task, they don't see that. Files that we attach stay inside as well.
- The answers to a report are only read by the person who has reported it. A comment for the client on
  any other task is read by all clients of the project who can see the task.
- A comment can't change sides. Correcting one that went out changes it for the client, too.
- The comment for a step is always internal.
- A report whose person can't work in the project any more goes to nobody, and the managers are told.
- The 5 reports per hour are counted for all projects together, per address (with IPv6 per network).
  Only the public forms are limited, clients who are signed in are not.

### Answer times

- They count for reports of clients and from public forms, by the priority that the task has now.
- The first answer is the first comment for the client. If the task is finished without one, that is
  the answer. When it is opened again, the clock for the solution goes on where it stopped.
- Which statuses are waiting is a tick on the page of the status; at the beginning it is “waiting”.
- Whether it was in time is written down when it happens. Later changes of the times don't touch it.
- In the report a month has the reports that came in it. One that is still open counts as too late as
  soon as its time is over, and not at all before.

### Approvals and accepting

- The last day itself still counts. On the next one the daily work decides, before the first page is
  shown.
- A refused condition would hold up the task for ever, so a manager can take the condition away. That
  stands in the history, like everything else.
- Clients see who has decided what, but the reasons only of other clients: ours could be internal.
- Clients can accept their own reports and whatever the project shows them. The 14 days begin when
  they can see it. When something is opened again, it has to be accepted again; stars that were given
  still count for the average.
- What a client says about a milestone stands on its page, because milestones have no comments.

### Keys and the interface for programs

`/api-help` describes every request with an example. It is the only description: change it together
with `api/`.

- Of a key only a hash and the first 6 characters are kept. With each request the rights are looked up
  anew, so a key loses at once what its owner loses, and nothing works any more when the owner is locked.
- A key for certain projects doesn't reach others, also public ones and also for the administrator.
  `User.limited_to` carries that to `projects/access.py`, which decides it like everything else.
- The 100 requests count for any 60 seconds, not for a minute of the clock. Refused ones (429) don't
  count; those with an error do. The count is in a small file per key, so that a program that only reads
  doesn't wait for the database.
- Whatever is misspelled in a request is an error, and isn't passed over.
- If the same reference is sent again, the answer is the task as it is now; nothing of the second request
  is taken, not even when it says something else. A task in the bin gives its reference free.
- Without a valid key `X-Requests-Left` is 0.

### Hooks

- A message says what is true when it is written, right after the change. Several changes in one go are
  one message, and a new task that is changed in the same go is only made. A task that is finished sends
  “task closed” and, if that was chosen too, “task changed”.
- Any answer from 200 to 299 counts as arrived. A redirect is an error: nobody has promised that the
  message is welcome somewhere else. The receiver has 10 seconds to say something.
- Only messages about the same task (also comments on it) wait for each other. The others overtake them.
- One of the server's processes does the sending; if it ends, another one takes over (`hooks.lock`). If
  the server stops while a message is on its way, that one is sent again: a receiver can recognise
  it by `X-Message`.
- While a hook is switched off, nothing new is written down for it. What was waiting is sent when it is switched on again.
- A hook hears only what its owner may see at that moment as a manager. Sent messages are kept for 30 days.
- Addresses inside the own network are possible, because that is where the other systems are.

### Importing tasks

- At most 10 MB and 5000 lines. The line of an error is the one in the file, so with line breaks in
  fields it isn't the number of the task.
- “Check” does the whole import and takes it back, so what it says is what will happen. If something
  has changed until “Bring in”, it is refused and shown anew.
- In a line that changes a task, an empty field empties it; columns that aren't chosen stay as they are.
- A line that can't be brought in takes the lines below it (its subtasks) along.
- Undoing removes the new tasks for good, not into the bin. It isn't possible any more when one of the
  tasks was changed, or has got a comment, hours, a file or a subtask. Of several imports that have
  changed the same tasks, the last one is undone first.

### Taking projects out and bringing them in

- The page says what isn't in the file. Types, statuses and fields are matched by name; those that are
  missing are made, and the page says which ones.
- A `#12` that belonged to the project gets its new number. One that belonged to another project would
  now mean a task that has nothing to do with it, so it stays as text (`\#12`).
- A name without an account is a `User` with the kind “name”: it stands on tasks and hours, but can't
  sign in or be given anything. If the person signs up later, that is somebody new.
- Nobody is told anything, and no hook hears of a project that is brought in.

### Screens

- Everybody who has the address sees what its owner sees, at that moment and with their rights, without
  links. If the owner loses the project or is locked, there is nothing to see.
- These pages are the only ones without `X-Frame-Options` and `frame-ancestors`.

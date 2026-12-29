from django.urls import path, register_converter
from django.urls.converters import StringConverter

from absences import views as absences
from activity import views as activity
from answers import views as answers
from api import key_views as keys
from api import views as api
from approvals import views as approvals
from backups import views as backups
from boards import views as boards
from clients import manage_views as doors
from clients import public_views as public
from clients import views as clients
from copying import views as copying
from custom import views as custom
from custom.models import Fixed, Step
from dashboards import views as dashboards
from documents import views as documents
from documents.models import Document, Folder, State
from hooks import views as hooks
from hours import views as hours
from imports import views as imports
from inbox import views as inbox
from keep import views as keep
from meetings import views as meetings
from money import views as money
from notices import views as notices
from past import views as past
from people import security_views as accounts
from people import team_views as teams
from people import views as people
from privacy import views as privacy
from projects import views as projects
from protocol import views as protocol
from reports import views as reports
from screens import views as screens
from skills import views as skills
from tables import views as tables
from tasks import bin_views as task_bin
from tasks import calendar_views as calendars
from tasks import list_views as lists
from tasks import milestone_views as milestones
from tasks import moving_views as moving
from tasks import repeat_views as repeating
from tasks import stretch_views as stretches
from tasks import timeline_views as timelines
from tasks import views as tasks
from things import views as things
from topics import views as topics
from transfer import views as transfer
from wiki import views as wiki
from workload import views as workload

from . import language, views


def _one_of(*words):
    """For a part of an address that can only be one of these words"""

    class OneOf(StringConverter):
        regex = "|".join(words)

    return OneOf


register_converter(_one_of("tasks", "milestones"), "finished")
register_converter(_one_of("accept", "not-accept", "rate"), "said")

urlpatterns = [
    path("", views.home, name="home"),
    path("language", language.choose, name="language"),
    # Other programs, with a key: see api.middleware
    path("api/tasks", api.tasks),
    path("api/tasks/<int:number>", api.task),
    path("api/tasks/<int:number>/comments", api.comments),
    path("api/tasks/<int:number>/hours", api.hours),
    path("api/tasks/<int:number>/files", api.files),
    path("api/files/<int:pk>", api.file),
    path("api/projects", api.projects),
    path("api/people", api.people),
    path("api/milestones", api.milestones),
    path("api/<path:rest>", api.nothing),
    path("api-help", api.help_page, name="api-help"),
    path("keys", keys.keys, name="keys"),
    path("keys/<int:pk>/withdraw", keys.withdraw, name="withdraw-key"),
    path("all-keys", keys.all_keys, name="all-keys"),
    path("all-keys/<int:pk>/withdraw", keys.withdraw_any, name="withdraw-any-key"),
    path("hooks", hooks.hooks, name="hooks"),
    path("hooks/<int:pk>/switch", hooks.switch, name="switch-hook"),
    path("hooks/<int:pk>/remove", hooks.remove, name="remove-hook"),
    path("hooks/<int:pk>/sent", hooks.sent, name="hook-sent"),
    path("hooks/<int:pk>/sent/<int:row>/again", hooks.send_again, name="send-again"),
    path("p/<str:key>/import", imports.new_import, name="import"),
    path("p/<str:key>/import/<int:pk>", imports.one_import, name="one-import"),
    path("p/<str:key>/imports", imports.imports, name="imports"),
    path("p/<str:key>/imports/<int:pk>/undo", imports.undo, name="undo-import"),
    path("p/<str:key>/take-out", transfer.take_out, name="take-out"),
    path("p/<str:key>/take-out/zip", transfer.zip_file, name="take-out-zip"),
    path("bring-in", transfer.bring_in, name="bring-in"),
    path("screens", screens.screens, name="screens"),
    path("screens/<int:pk>/withdraw", screens.withdraw, name="withdraw-screen"),
    path("screen/<str:secret>", screens.screen, name="screen"),
    path("signup", people.signup, name="signup"),
    path("signup/bring-in", backups.bring_in, name="bring-in-backup"),
    path("backup", backups.backup, name="backup"),
    path("backup/file", backups.backup_file, name="backup-file"),
    path("login", people.login, name="login"),
    path("logout", people.logout, name="logout"),
    path("login/code", accounts.login_code, name="login-code"),
    path("password/<str:secret>", accounts.new_password, name="new-password"),
    path("security", accounts.security, name="security"),
    path("security/second-step", accounts.set_up, name="set-up-second-step"),
    path("security/stop-second-step", accounts.stop_second_step, name="stop-second-step"),
    path("security/password", accounts.change_password, name="change-password"),
    path("security/sessions/<int:pk>/end", accounts.end_session, name="end-session"),
    path("security/my-data", privacy.my_data, name="my-data"),
    path("security/delete", privacy.delete_own, name="delete-own-account"),
    path("keep", keep.keep, name="keep"),
    path("keep/remove-now", keep.remove_now, name="remove-now"),
    path("protocol", protocol.protocol, name="protocol"),
    path("protocol/check", protocol.check, name="check-protocol"),
    path("people", people.people, name="people"),
    path("people/<int:pk>/locked", people.set_locked, name="set-locked"),
    path("people/demand-second-step", people.demand_second_step, name="demand-second-step"),
    path("people/<int:pk>/stop-second-step", people.stop_second_step, name="stop-second-step-of"),
    path("people/<int:pk>/password-link", people.password_link, name="password-link"),
    path("people/<int:pk>/delete", privacy.delete_account, name="delete-account"),
    path("people/<int:pk>/week-hours", hours.save_week_hours, name="save-week-hours"),
    path(
        "people/<int:pk>/week-hours/<int:setting>/remove",
        hours.remove_week_hours,
        name="remove-week-hours",
    ),
    path("people/<int:pk>/holidays", absences.save_holidays, name="save-holidays"),
    path("teams", teams.teams, name="teams"),
    path("teams/<int:pk>", teams.team, name="team"),
    path("teams/<int:pk>/people", teams.add_person, name="add-person"),
    path("teams/<int:pk>/people/<int:person>/remove", teams.remove_person, name="remove-person"),
    path("teams/<int:pk>/delete", teams.delete, name="delete-team"),
    path("absences", absences.absences, name="absences"),
    path("absences/<int:pk>/remove", absences.remove, name="remove-absence"),
    path("absence-requests", absences.requests, name="absence-requests"),
    path(
        "absence-requests/<int:pk>/approve",
        absences.judge,
        {"approved": True},
        name="approve-absence",
    ),
    path(
        "absence-requests/<int:pk>/refuse",
        absences.judge,
        {"approved": False},
        name="refuse-absence",
    ),
    path("away", absences.away, name="away"),
    path("workload", workload.workload, name="workload"),
    path("workload/<int:pk>/<str:monday>", workload.week, name="workload-week"),
    path("skills", skills.skills, name="skills"),
    path("skills/<int:pk>/remove", skills.remove, name="remove-skill"),
    path("skills/give", skills.give, name="give-skill"),
    path("skills/given/<int:pk>/remove", skills.take_away, name="take-skill-away"),
    path("things", things.things, name="things"),
    path("things-calendar", things.calendar, name="things-calendar"),
    path("types", custom.types, name="types"),
    path("types/<int:pk>", custom.types, name="type"),
    path("types/<int:pk>/up", custom.type_up, name="type-up"),
    path("fields", custom.fields, name="fields"),
    path("fields/<int:pk>", custom.field, name="field"),
    path("fields/<int:pk>/entries/<int:entry>", custom.entry, name="entry"),
    path("fields/<int:pk>/entries/<int:entry>/remove", custom.remove_entry, name="remove-entry"),
    path("statuses", custom.statuses, name="statuses"),
    path("statuses/<int:pk>", custom.statuses, name="status"),
    path("statuses/<int:pk>/german-name", custom.german_status, name="german-status"),
    path("statuses/<int:pk>/up", custom.status_up, name="status-up"),
    path("steps", custom.steps, name="steps"),
    path("steps/fixed", custom.steps, {"part": "fixed_form"}, name="fix-field"),
    path("steps/parent", custom.steps, {"part": "parent_form"}, name="set-parent-status"),
    path("steps/<int:pk>/remove", custom.remove_step, {"model": Step}, name="remove-step"),
    path("steps/fixed/<int:pk>/remove", custom.remove_step, {"model": Fixed}, name="remove-fixed"),
    path("holidays", projects.holidays, name="holidays"),
    path("holidays/<int:pk>/remove", projects.remove_holiday, name="remove-holiday"),
    path("way/<path:name>", custom.way, name="way"),
    path("projects", projects.projects, name="projects"),
    path("new-project", projects.new_project, name="new-project"),
    path("templates", projects.templates, name="templates"),
    path("copy-project", copying.copy_project, name="copy-project"),
    path("archive", projects.archived, name="archive"),
    path("archive/<str:key>/bring-back", projects.bring_back, name="bring-back-project"),
    path("p/<str:key>", projects.project, name="project"),
    path("p/<str:key>/settings", projects.settings, name="project-settings"),
    path("p/<str:key>/archive", projects.put_away, name="put-in-archive"),
    path("p/<str:key>/insert", copying.insert, name="insert-template"),
    path("p/<str:key>/task-bin", task_bin.page, name="task-bin"),
    path("p/<str:key>/task-bin/<int:pk>/bring-back", task_bin.bring_back, name="bring-back-task"),
    path("p/<str:key>/members", projects.members, name="project-members"),
    path("p/<str:key>/members/<int:pk>/remove", projects.remove_member, name="remove-member"),
    path("p/<str:key>/members/teams", projects.add_team, name="add-team"),
    path("p/<str:key>/members/teams/<int:pk>/remove", projects.remove_team, name="remove-team"),
    path("p/<str:key>/new-task", tasks.new_task, name="new-task"),
    path("p/<str:key>/tasks", lists.task_list, name="project-tasks"),
    path("p/<str:key>/tasks.csv", lists.as_csv),
    path("p/<str:key>/tasks/views", lists.save_view),
    path("p/<str:key>/tasks/change", lists.change_picked),
    path("p/<str:key>/boards", boards.boards, name="boards"),
    path("p/<str:key>/boards/<int:pk>", boards.board, name="board"),
    path("p/<str:key>/boards/<int:pk>/edit", boards.boards, name="edit-board"),
    path("p/<str:key>/boards/<int:pk>/delete", boards.delete, name="delete-board"),
    path("p/<str:key>/boards/<int:pk>/move", boards.move),
    path("p/<str:key>/boards/<int:pk>/cards", boards.add),
    path("p/<str:key>/boards/<int:pk>/limits", boards.set_limit),
    path("p/<str:key>/stretch-board", boards.board, name="stretch-board"),
    path("p/<str:key>/stretch-board/move", boards.move),
    path("p/<str:key>/stretch-board/cards", boards.add),
    path("p/<str:key>/stretch-board/limits", boards.set_limit),
    path("p/<str:key>/timeline", timelines.timeline, name="timeline"),
    path("p/<str:key>/timeline/move", timelines.move, name="timeline-move"),
    path("p/<str:key>/plan-again", timelines.plan_again, name="plan-again"),
    path("p/<str:key>/plans", timelines.plans, name="plans"),
    path("p/<str:key>/plans/<int:pk>", timelines.compare, name="compare-plan"),
    path("p/<str:key>/stretches", stretches.stretches, name="stretches"),
    path("p/<str:key>/stretches/<int:pk>", stretches.edit, name="stretch"),
    path("p/<str:key>/stretches/<int:pk>/start", stretches.start, name="start-stretch"),
    path("p/<str:key>/stretches/<int:pk>/finish", stretches.finish, name="finish-stretch"),
    path("p/<str:key>/stretches/<int:pk>/delete", stretches.delete, name="delete-stretch"),
    path("p/<str:key>/stretch-days", stretches.days, name="stretch-days"),
    path("p/<str:key>/store/<int:number>/up", stretches.up, name="store-up"),
    path("p/<str:key>/store/<int:number>", stretches.put, name="store-put"),
    path("p/<str:key>/milestones", milestones.new_milestone, name="milestones"),
    path("p/<str:key>/roadmap", milestones.roadmap, name="roadmap"),
    path("p/<str:key>/calendar", calendars.month, name="project-calendar"),
    path("p/<str:key>/calendar/move", calendars.move, name="project-calendar-move"),
    path("m/<int:pk>", milestones.milestone, name="milestone"),
    path("m/<int:pk>/close", milestones.close, name="close-milestone"),
    path("m/<int:pk>/open", milestones.reopen, name="open-milestone"),
    path("m/<int:pk>/done", milestones.done, name="milestone-done"),
    path("m/<int:pk>/done.md", milestones.done_file, name="milestone-done-file"),
    path("calendar", calendars.month, name="calendar"),
    path("calendar/move", calendars.move, name="calendar-move"),
    path("calendar/<str:secret>.ics", calendars.for_phone, name="calendar-for-phone"),
    path("calendar-address", calendars.address, name="calendar-address"),
    path("timeline", timelines.timelines, name="timelines"),
    path("tasks", lists.task_list, name="all-tasks"),
    path("tasks.csv", lists.as_csv),
    path("tasks/views", lists.save_view),
    path("tasks/change", lists.change_picked),
    path("views/<int:pk>/delete", lists.delete_view, name="delete-view"),
    path("t/<int:number>/quick", lists.quick_change, name="quick-change"),
    path("t/<int:number>/take", tasks.take, name="take-task"),
    path("t/<int:number>/hand-out", tasks.hand_out, name="hand-out-task"),
    path("t/<int:number>/who", workload.who, name="who"),
    path("t/<int:number>/give/<int:pk>", workload.give, name="give-task"),
    path("t/<int:number>/skills", skills.add_needed, name="add-needed-skill"),
    path("t/<int:number>/skills/<int:pk>/remove", skills.remove_needed, name="remove-needed-skill"),
    path("t/<int:number>/reservations", things.reserve, name="reserve-thing"),
    path("t/<int:number>/reservations/<int:pk>/remove", things.remove, name="remove-reservation"),
    path("t/<int:number>/reservations/<int:pk>/keep", things.keep, name="keep-reservation"),
    path("t/<int:number>", tasks.task, name="task"),
    path("t/<int:number>/comments", tasks.add_comment, name="add-comment"),
    path("t/<int:number>/comments/<int:pk>", tasks.edit_comment, name="edit-comment"),
    path("t/<int:number>/files", tasks.add_file, name="add-file"),
    path("t/<int:number>/files/<int:pk>", tasks.download, name="download"),
    path("t/<int:number>/relations", tasks.new_relation, name="add-relation"),
    path("t/<int:number>/relations/<int:pk>/remove", tasks.delete_relation, name="remove-relation"),
    path("t/<int:number>/checks", tasks.add_check, name="add-check"),
    path("t/<int:number>/checks/<int:pk>", tasks.set_checked, name="set-checked"),
    path("t/<int:number>/checks/<int:pk>/remove", tasks.delete_check, name="remove-check"),
    path("t/<int:number>/watch", tasks.set_watching, {"watching": True}, name="watch"),
    path("t/<int:number>/unwatch", tasks.set_watching, {"watching": False}, name="unwatch"),
    path("t/<int:number>/copy", tasks.copy, name="copy-task"),
    path("t/<int:number>/delete", tasks.delete, name="delete-task"),
    path("t/<int:number>/move", moving.move, name="move-task"),
    path("t/<int:number>/repeat", repeating.save, name="save-repeat"),
    path("t/<int:number>/repeat/pause", repeating.act, {"what": "pause"}, name="pause-repeat"),
    path("t/<int:number>/repeat/resume", repeating.act, {"what": "resume"}, name="resume-repeat"),
    path("t/<int:number>/repeat/stop", repeating.act, {"what": "stop"}, name="stop-repeat"),
    path("t/<int:number>/hours", hours.add_entry, name="add-time"),
    path("t/<int:number>/hours/<int:pk>", hours.edit_entry, name="edit-time"),
    path("t/<int:number>/hours/<int:pk>/delete", hours.delete_entry, name="delete-time"),
    path("t/<int:number>/clock", hours.start, name="start-clock"),
    path("clock", hours.clock, name="clock"),
    path("clock/stop", hours.stop, name="stop-clock"),
    path("clock/drop", hours.drop, name="drop-clock"),
    path("week", hours.week, name="week"),
    path("months", hours.months, name="months"),
    path("months/<str:name>/hand-in", hours.hand_in_month, name="hand-in"),
    path("approve", hours.approvals, name="approve"),
    path("approve/<int:pk>", hours.judge, {"approved": True}, name="approve-month"),
    path("approve/<int:pk>/give-back", hours.judge, {"approved": False}, name="give-back"),
    path("missing", hours.missing, name="missing"),
    path("hours", hours.hours, name="hours"),
    path("hours.csv", hours.hours_file),
    path("time-history", hours.time_history, name="time-history"),
    path("work-kinds", hours.work_kinds, name="work-kinds"),
    path("work-kinds/<int:pk>/remove", hours.remove_kind, name="remove-kind"),
    path("rates", money.rates, name="rates"),
    path("rates/<int:pk>/remove", money.remove_rate, name="remove-rate"),
    path("p/<str:key>/costs", money.costs, name="costs"),
    path("p/<str:key>/costs/<int:pk>", money.edit_cost, name="edit-cost"),
    path("p/<str:key>/costs/<int:pk>/delete", money.delete_cost, name="delete-cost"),
    path("p/<str:key>/budget", money.budget, name="budget"),
    path("p/<str:key>/budget/<int:pk>/remove", money.remove_budget_line, name="remove-budget"),
    path("p/<str:key>/new-invoice", money.new_invoice, name="new-invoice"),
    path("i/<str:number>.pdf", money.invoice_file, name="invoice-file"),
    path("i/<str:number>", money.invoice, name="invoice"),
    path("i/<str:number>/cancel", money.cancel_invoice, name="cancel-invoice"),
    path("i/<str:number>/paid", money.save_paid, name="save-paid"),
    path("invoices", money.invoices, name="invoices"),
    path("money", money.money, name="money"),
    path("p/<str:key>/documents", documents.folder, name="documents"),
    path("p/<str:key>/documents/folders", documents.add_folder, name="add-folder"),
    path("p/<str:key>/documents/files", documents.upload, name="upload"),
    path("p/<str:key>/documents.zip", documents.as_zip, name="zip"),
    path("p/<str:key>/documents/<int:pk>", documents.folder, name="folder"),
    path("p/<str:key>/documents/<int:pk>/folders", documents.add_folder, name="add-folder"),
    path("p/<str:key>/documents/<int:pk>/files", documents.upload, name="upload"),
    path("p/<str:key>/documents/<int:pk>/zip", documents.as_zip, name="zip"),
    path("p/<str:key>/documents/<int:pk>/delete", documents.delete_folder, name="delete-folder"),
    path("p/<str:key>/find-document", documents.find, name="find-document"),
    path("p/<str:key>/bin", documents.bin_page, name="bin"),
    *(
        path(
            f"p/<str:key>/bin/{what}/<int:pk>/{action}",
            documents.from_bin,
            {"model": model, "back": back},
            name=f"{action}-{what}",
        )
        for what, model in (("folder", Folder), ("document", Document))
        for action, back in (("bring-back", True), ("delete-for-good", False))
    ),
    path("d/<int:number>", documents.document, name="document"),
    path("d/<int:number>/versions", documents.add_version, name="add-version"),
    path("d/<int:number>/versions/<int:version>", documents.download, name="download-version"),
    path("d/<int:number>/versions/<int:version>/picture", documents.picture, name="picture"),
    path("d/<int:number>/reserve", documents.reserve, name="reserve"),
    path("d/<int:number>/give-back", documents.give_back, name="give-back-document"),
    path(
        "d/<int:number>/hand-in",
        documents.judge,
        {"state": State.CHECKING},
        name="hand-in-document",
    ),
    path("d/<int:number>/release", documents.judge, {"state": State.RELEASED}, name="release"),
    path("d/<int:number>/send-back", documents.judge, {"state": State.DRAFT}, name="send-back"),
    path("d/<int:number>/tasks", documents.link_task, name="link-task"),
    path("d/<int:number>/tasks/<int:task>/remove", documents.unlink_task, name="unlink-task"),
    path("d/<int:number>/delete", documents.delete_document, name="delete-document"),
    path("limits", documents.limits, name="limits"),
    path("p/<str:key>/meetings", meetings.meetings, name="meetings"),
    path("p/<str:key>/decisions", meetings.decisions, name="decisions"),
    path("meeting/<int:pk>", meetings.meeting, name="meeting"),
    path("meeting/<int:pk>.pdf", meetings.pdf, name="meeting-pdf"),
    path("meeting/<int:pk>.ics", meetings.ics, name="meeting-ics"),
    path("meeting/<int:pk>/delete", meetings.delete, name="delete-meeting"),
    path("meeting/<int:pk>/answer", meetings.answer, name="answer"),
    path("meeting/<int:pk>/people/<int:person>", meetings.was_there, name="was-there"),
    path("meeting/<int:pk>/points", meetings.add_point, name="add-point"),
    path("meeting/<int:pk>/points/<int:root>", meetings.write, name="write"),
    path("meeting/<int:pk>/points/<int:root>/edit", meetings.edit_point, name="edit-point"),
    path("meeting/<int:pk>/points/<int:root>/up", meetings.point_up, name="point-up"),
    path("meeting/<int:pk>/points/<int:root>/dealt-with", meetings.dealt_with, name="dealt-with"),
    path("meeting/<int:pk>/points/<int:root>/remove", meetings.remove_point, name="remove-point"),
    path("meeting/<int:pk>/entries/<int:entry>", meetings.edit_entry, name="edit-entry"),
    path("meeting/<int:pk>/entries/<int:entry>/remove", meetings.remove_entry, name="remove-meeting-entry"),
    path("meeting/<int:pk>/entries/<int:entry>/task", meetings.make_task, name="make-task"),
    path("meeting/<int:pk>/close", meetings.close, name="close-minutes"),
    path("meeting/<int:pk>/objections", meetings.add_objection, name="add-objection"),
    path("meeting/<int:pk>/reopen", meetings.reopen, name="reopen-minutes"),
    path("p/<str:key>/topics", topics.topics, name="topics"),
    path("p/<str:key>/topics/<int:pk>", topics.topic, name="topic"),
    path("p/<str:key>/topics/<int:pk>/replies", topics.add_reply, name="add-reply"),
    path(
        "p/<str:key>/topics/<int:pk>/replies/<int:reply>/solution",
        topics.set_solution,
        name="mark-solution",
    ),
    path(
        "p/<str:key>/topics/<int:pk>/pinned", topics.set_box, {"name": "pinned"}, name="pin-topic"
    ),
    path(
        "p/<str:key>/topics/<int:pk>/closed", topics.set_box, {"name": "closed"}, name="close-topic"
    ),
    path("inbox", inbox.inbox, name="inbox"),
    path("inbox/read", inbox.read_all, name="read-all"),
    path("inbox/<int:pk>/open", inbox.open_message, name="open-message"),
    path("inbox/<int:pk>/read", inbox.read, name="read-message"),
    path("inbox/<int:pk>/later", inbox.later, name="message-later"),
    path("inbox-settings", inbox.settings, name="inbox-settings"),
    path("inbox-settings/wanted/<str:name>", inbox.set_wanted, name="set-wanted"),
    path("inbox-settings/project", inbox.save_project, name="save-project-reason"),
    path("inbox-settings/mute", inbox.mute, name="mute-project"),
    path("inbox-settings/mute/<int:pk>/remove", inbox.unmute, name="unmute-project"),
    path("inbox-settings/stand-in", inbox.save_stand_in, name="save-stand-in"),
    path("daily", inbox.daily, name="daily"),
    path("activity", activity.activity, name="all-activity"),
    path("p/<str:key>/activity", activity.activity, name="activity"),
    path("notices", notices.notices, name="notices"),
    path("notices/<int:pk>/remove", notices.remove, name="remove-notice"),
    path("notices/<int:pk>/seen", notices.seen, name="seen-notice"),
    path("p/<str:key>/reports", reports.reports, name="reports"),
    path("p/<str:key>/reports/new", reports.new, name="new-report"),
    path("p/<str:key>/reports/<int:pk>", reports.report, name="report"),
    path("p/<str:key>/reports/<int:pk>/new-figures", reports.new_figures, name="new-figures"),
    path("p/<str:key>/reports/<int:pk>/delete", reports.delete, name="delete-report"),
    path("portfolio", reports.portfolio, name="portfolio"),
    path("dashboard", dashboards.dashboard, name="dashboard"),
    path("dashboard/blocks", dashboards.add, name="add-block"),
    path("dashboard/blocks/<int:pk>/remove", dashboards.remove, name="remove-block"),
    path("dashboard/blocks/<int:pk>/move", dashboards.move, name="move-block"),
    path("dashboard/share", dashboards.share, name="share-dashboard"),
    path("dashboard/share/<str:key>/remove", dashboards.unshare, name="unshare-dashboard"),
    path("dashboards/<int:pk>", dashboards.shared, name="shared-dashboard"),
    path("p/<str:key>/dashboards", dashboards.of_project, name="project-dashboards"),
    path("table", tables.table, name="table"),
    path("table.csv", tables.as_csv),
    path("table/tasks", tables.cell),
    path("table/save", tables.save, name="save-table"),
    path("table/<int:pk>/sending", tables.save_sending, name="save-sending"),
    path("table/<int:pk>/delete", tables.delete, name="delete-table"),
    path("inbox/<int:pk>/table", tables.sent, name="sent-table"),
    path("p/<str:key>/over-time", past.over_time, name="over-time"),
    path("p/<str:key>/how-long", past.how_long, name="how-long"),
    path("p/<str:key>/clients", doors.clients, name="clients"),
    path("p/<str:key>/clients/people", doors.invite_client, name="invite-client"),
    path("p/<str:key>/clients/people/<int:pk>/remove", doors.remove, name="remove-client"),
    path("p/<str:key>/answer-report", answers.report, name="answer-report"),
    path("answer-times", answers.answer_times, name="answer-times"),
    path("t/<int:number>/approvals", approvals.ask, name="ask-approval"),
    path("t/<int:number>/approvals/<int:pk>", approvals.answer, name="answer-approval"),
    path(
        "t/<int:number>/approvals/<int:pk>/no-condition",
        approvals.drop_condition,
        name="drop-condition",
    ),
    path(
        "t/<int:number>/approvals/<int:pk>/files/<int:file>", approvals.file, name="approval-file"
    ),
    # Only these are open for clients, see clients.middleware.
    path("client", clients.home, name="client"),
    path("client/reports/<int:pk>", clients.report, name="client-report"),
    path("client/reports/<int:pk>/answer", clients.answer_report, name="answer-client-report"),
    path("client/reports/<int:pk>/photos/<int:photo>", clients.report_photo, name="client-photo"),
    path("client/approvals/<int:pk>", clients.approval, name="client-approval"),
    path(
        "client/approvals/<int:pk>/files/<int:file>",
        clients.approval_file,
        name="client-approval-file",
    ),
    path("client/<str:key>", clients.project, name="client-project"),
    path("client/<str:key>/reports", clients.new_report, name="new-client-report"),
    path("client/<str:key>/documents/<int:number>", clients.document, name="client-document"),
    path("client/<str:key>/invoices/<str:number>.pdf", clients.invoice, name="client-invoice"),
    path("client/<str:key>/<finished:kind>/<int:pk>", clients.thing, name="client-thing"),
    path(
        "client/<str:key>/<finished:kind>/<int:pk>/<said:action>",
        clients.act_on_thing,
        name="client-act",
    ),
    path("invitation/<str:secret>", public.invitation, name="invitation"),
    path("form/<str:secret>", public.form, name="public-form"),
    path("report/<str:secret>", public.report, name="guest-report"),
    path("report/<str:secret>/answer", public.answer, name="answer-guest-report"),
    path("report/<str:secret>/photos/<int:pk>", public.photo, name="guest-photo"),
    path("my-tasks", tasks.my_tasks, name="my-tasks"),
    path("search", tasks.search, name="search"),
    *(
        path(prefix + address, view, name=name)
        # The same for the wiki of a project and the one of the firm. Behind "wiki/" there are only
        # titles of pages, which can be anything; so everything else has another address.
        for prefix in ("p/<str:key>/", "")
        for address, view, name in (
            ("wiki", wiki.tree, "wiki"),
            ("wiki/<path:title>", wiki.page, "wiki-page"),
            ("wiki-lists", wiki.lists, "wiki-lists"),
            ("new-page", wiki.new_page, "new-page"),
            ("wiki-pages/<int:pk>/edit", wiki.edit, "wiki-edit"),
            ("wiki-pages/<int:pk>/book", wiki.book, "wiki-book"),
            ("wiki-pages/<int:pk>/protected", wiki.protect, "wiki-protect"),
            ("wiki-pages/<int:pk>/delete", wiki.delete, "wiki-delete"),
            ("wiki-pages/<int:pk>/files", wiki.add_file, "wiki-add-file"),
            ("wiki-pages/<int:pk>/files/<int:file>", wiki.file, "wiki-file"),
            ("wiki-pages/<int:pk>/files/<int:file>/remove", wiki.remove_file, "wiki-remove-file"),
            ("wiki-pages/<int:pk>/versions", wiki.versions, "wiki-versions"),
            ("wiki-pages/<int:pk>/versions/<int:number>", wiki.version, "wiki-version"),
            (
                "wiki-pages/<int:pk>/versions/<int:number>/bring-back",
                wiki.bring_back,
                "wiki-bring-back",
            ),
            ("wiki-pages/<int:pk>/compare", wiki.compare, "wiki-compare"),
        )
    ),
]

handler400 = views.bad_request
handler403 = views.forbidden
handler404 = views.not_found

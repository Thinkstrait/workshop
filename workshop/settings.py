import os
from pathlib import Path
from zoneinfo import ZoneInfo

from django.core.management.utils import get_random_secret_key

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DATA_DIR") or BASE_DIR / "data").resolve()
FILES_DIR = DATA_DIR / "files"
UPLOAD_DIR = DATA_DIR / "uploads"  # files on their way in
USAGE_ROOT = DATA_DIR / "usage"  # when each key was used, see api.usage
PROTOCOL = DATA_DIR / "protocol.jsonl"  # see protocol.book
for folder in (DATA_DIR, FILES_DIR, UPLOAD_DIR):
    folder.mkdir(parents=True, exist_ok=True)


def _secret_key():
    """Made once per installation. run.sh migrates before the server starts, so there is no race."""
    path = DATA_DIR / "secret_key"
    if not path.exists() or not path.read_text().strip():
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            f.write(get_random_secret_key())
    return path.read_text().strip()


def _time_zone():
    """The time zone of the server decides which day is today."""
    candidates = [os.environ.get("TZ", "").lstrip(":")]
    if Path("/etc/localtime").is_symlink():
        candidates.append(os.path.realpath("/etc/localtime").partition("zoneinfo/")[2])
    if Path("/etc/timezone").is_file():
        candidates.append(Path("/etc/timezone").read_text().strip())
    for name in candidates:
        try:
            if name:
                ZoneInfo(name)
                return name
        except (ValueError, OSError, LookupError):
            continue
    return "UTC"


SECRET_KEY = _secret_key()
# Whether everything comes through a web server in front. Only then its X-Forwarded-For is believed.
BEHIND_PROXY = os.environ.get("BEHIND_PROXY", "").lower() in ("1", "yes", "true")
DEBUG = False
# The name of the server is not known here; no address is ever built from the Host header.
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "workshop",
    "people",
    "protocol",
    "keep",
    "projects",
    "custom",
    "tasks",
    "clients",
    "approvals",
    "answers",
    "skills",
    "things",
    "boards",
    "hours",
    "absences",
    "workload",
    "money",
    "documents",
    "wiki",
    "meetings",
    "topics",
    "inbox",
    "activity",
    "notices",
    "reports",
    "tables",
    "past",
    "dashboards",
    "api",
    "hooks",
    "imports",
    "transfer",
    "screens",
]

MIDDLEWARE = [
    "workshop.middleware.AsBroughtIn",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "workshop.middleware.PrivatePages",
    "protocol.middleware.WriteDown",
    "workshop.middleware.OwnChangesFirst",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "workshop.language.Language",
    # What begins with /api/ is for other programs with a key, and for nobody else.
    "api.middleware.Keys",
    # Every page needs a signed-in person unless it says otherwise.
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    "clients.middleware.ClientsStayOutside",
    "people.middleware.SignedIn",
    "inbox.middleware.DailyWork",
    "projects.middleware.ArchiveIsClosed",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "workshop.urls"
WSGI_APPLICATION = "workshop.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "OPTIONS": {
            # Finds the texts of the pages for the translation
            "loaders": [("django.template.loaders.cached.Loader", ["workshop.pages.Loader"])],
            "builtins": ["workshop.templatetags.saying"],
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "hours.context.clock",
                "money.context.money",
                "inbox.context.inbox",
                "notices.context.notices",
            ],
        },
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "workshop.sqlite3",
        "CONN_MAX_AGE": None,
        "OPTIONS": {
            # A transaction takes the write lock when it begins, so "read, check, write"
            # can't be interleaved with the same thing done by somebody else.
            "transaction_mode": "IMMEDIATE",
            "timeout": 20,
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA secure_delete=ON;",
        },
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_USER_MODEL = "people.User"
LOGIN_URL = "/login"
AUTH_PASSWORD_VALIDATORS = [{"NAME": "people.passwords.Validator"}]  # for manage.py changepassword
SESSION_COOKIE_AGE = 30 * 24 * 60 * 60

LANGUAGE_CODE = "en"
LANGUAGES = [("en", "English"), ("de", "Deutsch")]  # see workshop.says
FORMAT_MODULE_PATH = ["workshop.formats"]
USE_TZ = True
TIME_ZONE = _time_zone()

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
WHITENOISE_USE_FINDERS = True

MEDIA_ROOT = FILES_DIR  # never served directly, see tasks.views, documents.views, wiki.views
FILE_UPLOAD_TEMP_DIR = UPLOAD_DIR
FILE_UPLOAD_PERMISSIONS = 0o600
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024  # text of a form, attached files don't count
DATA_UPLOAD_MAX_NUMBER_FIELDS = 10_000  # a week sheet has seven for each task

CSRF_FAILURE_VIEW = "workshop.views.csrf_failure"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"stderr": {"class": "logging.StreamHandler"}},
    "loggers": {
        "django": {"handlers": ["stderr"], "level": "ERROR", "propagate": False},
    },
}

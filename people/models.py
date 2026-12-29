from secrets import token_urlsafe

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.sessions.models import Session
from django.db import models
from django.utils import timezone
from django.utils.crypto import salted_hmac

from workshop.says import later, say


class UserManager(BaseUserManager):
    """Everybody. Wherever somebody of the firm is chosen or counted, it is .staff() instead: a
    client is nobody to whom a task could be given, and is in no list."""

    def staff(self):
        return self.filter(kind=Kind.STAFF)

    def ours(self):
        """Those of the firm and names without an account: whose tasks and hours there can be"""
        return self.filter(kind__in=[Kind.STAFF, Kind.NAME])

    def with_account(self):
        """Those of the firm and clients, not names and people who have left"""
        return self.filter(kind__in=[Kind.STAFF, Kind.CLIENT])

    def working(self):
        """Those of the firm who can sign in"""
        return self.staff().filter(is_active=True)

    def get_by_natural_key(self, email):
        return self.get(email=email.strip().lower())

    def sign_up(self, name, email, password_hash):
        """Call inside a transaction: the very first person becomes the administrator."""
        return self.create(
            name=name,
            email=email.strip().lower(),
            password=password_hash,
            is_admin=not self.exists(),
        )


class Kind(models.TextChoices):
    STAFF = "staff", later("staff")  # who belongs to the firm
    CLIENT = "client", later("client")  # invited by a manager, see clients.access for what they see
    GUEST = "guest", later("guest")  # has filled in a public form; can never sign in
    # Somebody of the firm from which a project was brought in, see transfer. Can never sign in.
    NAME = "name", later("name")


class User(AbstractBaseUser):
    kind = models.CharField(max_length=10, choices=Kind, default=Kind.STAFF)
    name = models.CharField(max_length=100)
    email = models.EmailField(unique=True)  # always lower case
    is_admin = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)  # False: locked
    session_round = models.PositiveIntegerField(default=0)
    # The secret in the address of the calendar for the phone, None: not needed yet
    calendar_secret = models.CharField(max_length=64, unique=True, null=True)
    # How many days of holiday a person has in a year, see absences.days
    holidays = models.DecimalField(max_digits=4, decimal_places=1, default=30)
    # Of a name without an account: the address on the other server. It isn't the .email, so that this
    # person can still sign up here.
    known_email = models.EmailField(blank=True)
    # "": never chosen, then the browser decides, see workshop.language
    language = models.CharField(max_length=2, blank=True)
    # Signing in, see people.signing
    wrong_tries = models.PositiveSmallIntegerField(default=0)  # in a row
    locked_until = models.DateTimeField(null=True)  # after too many of them
    second_step = models.CharField(max_length=64, blank=True)  # the secret; "": switched off
    # The number of the half minute whose code was used last, so that no code works twice
    second_step_used = models.BigIntegerField(default=0)
    left_at = models.DateTimeField(null=True)  # the account was deleted, see privacy.leaving
    created_at = models.DateTimeField(auto_now_add=True)

    # Not in the database: somebody who comes with a key that is only for certain projects doesn't see
    # the others. The numbers of those projects; None: no limit. See api.middleware, projects.access.
    limited_to = None

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["name"]
    objects = UserManager()

    class Meta:
        ordering = ["name", "email"]

    def __str__(self):
        return self.name

    @property
    def is_staff(self):
        return self.kind == Kind.STAFF

    @property
    def is_ours(self):
        """Writes for the firm, also when it was on another server"""
        return self.kind in (Kind.STAFF, Kind.NAME)

    @property
    def shown_email(self):
        return self.known_email or self.email

    @property
    def is_client(self):
        return self.kind == Kind.CLIENT

    @property
    def locked(self):
        return not self.is_active

    def set_locked(self, locked):
        """Locking ends all sessions for good: unlocking later doesn't revive them."""
        if locked and self.is_active:
            self.session_round += 1
            SignIn.end(self.sign_ins.all())
        self.is_active = not locked
        self.save(update_fields=["is_active", "session_round"])

    def new_calendar_secret(self):
        """Whoever knows it can read this person's calendar, until there is a newer one."""
        self.calendar_secret = token_urlsafe(32)
        self.save(update_fields=["calendar_secret"])

    def get_session_auth_hash(self):
        # A session is only valid as long as this value stays the same.
        return salted_hmac(
            "people.User.session", f"{self.password}:{self.session_round}", algorithm="sha256"
        ).hexdigest()


class SpareCode(models.Model):
    """For the second step when the phone isn't there. It is deleted when it is used."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="spare_codes")
    digest = models.CharField(max_length=64)


class PasswordLink(models.Model):
    """With it somebody who has forgotten the password chooses a new one. There is only the newest
    one, and only its digest is kept."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="password_link")
    digest = models.CharField(max_length=64, unique=True)
    until = models.DateTimeField()


class SignIn(models.Model):
    """A browser in which somebody is signed in. It belongs to a session of Django and ends with it."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="sign_ins")
    session_key = models.CharField(max_length=40, unique=True)
    browser = models.CharField(max_length=300, blank=True)  # as it calls itself
    since = models.DateTimeField(default=timezone.now)
    last_used = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-last_used", "-pk"]

    @staticmethod
    def end(sign_ins):
        """Signed out there at once"""
        keys = list(sign_ins.values_list("session_key", flat=True))
        Session.objects.filter(pk__in=keys).delete()
        SignIn.objects.filter(session_key__in=keys).delete()


class SignInRules(models.Model):
    """There is one row at most, none as long as nobody has changed anything."""

    second_step_for_managers = models.BooleanField(default=False)

    @classmethod
    def now(cls):
        return cls.objects.first() or cls()


class Team(models.Model):
    """Masons, carpenters ... The lead always belongs to it. Whatever people get through a team (a
    role in a project, tasks) they have as long as they are in it, so it is never written down for
    each of them."""

    name = models.CharField(max_length=100)
    lead = models.ForeignKey(User, on_delete=models.PROTECT, related_name="leads")
    people = models.ManyToManyField(User, related_name="teams")

    class Meta:
        ordering = ["name", "pk"]

    def __str__(self):
        """As it stands where it could be a person as well"""
        return say("Team {name}", name=self.name)


def choice_labels(users):
    """{id: name}, with the e-mail address added only for people who share a name."""
    users = list(users)
    names = [u.name for u in users]
    return {
        u.pk: f"{u.name} ({u.shown_email})" if names.count(u.name) > 1 else u.name for u in users
    }

"""Who can approve a holiday, and who learns why somebody is away."""

from people.models import Team, User


def led_by(user):
    """Everybody in a team of which this person is the lead"""
    return User.objects.filter(teams__in=Team.objects.filter(lead=user)).distinct()


def judges_any(user):
    """Whether the page with the holidays that wait is for this person"""
    return user.is_admin or user.leads.exists()


def judged_by(user, absences):
    """Those that this person can approve or refuse: never their own"""
    absences = absences.exclude(user=user)
    return absences if user.is_admin else absences.filter(user__in=led_by(user))


def sees_reason(user):
    """A function that says whether the user learns why the person with this number is away"""
    if user.is_admin:
        return lambda person: True
    known = {user.pk, *led_by(user).values_list("pk", flat=True)}
    return known.__contains__


def has_judge(person):
    """Whether there is anybody who could approve a holiday of this person"""
    others = User.objects.working().exclude(pk=person.pk)
    return (
        others.filter(is_admin=True).exists()
        or others.filter(leads__in=person.teams.all()).exists()
    )

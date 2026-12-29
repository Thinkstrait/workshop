from django import forms

from workshop.forms import BaseForm, text_field
from workshop.says import later, say

from .models import User
from .passwords import SHORTEST, refusal_of


def email_field(missing=later("Enter an e-mail address.")):
    return forms.EmailField(
        label=later("E-mail"),
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
        max_length=254,
        error_messages={
            "required": missing,
            "invalid": later("This is not a valid e-mail address."),
            "max_length": later("This e-mail address is too long."),
        },
    )


def password_field(autocomplete, label=later("Password"), **kwargs):
    return forms.CharField(
        label=label,
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": autocomplete}),
        error_messages={"required": later("Enter a password.")},
        **kwargs,
    )


PASSWORD_HINT = later(
    "At least {SHORTEST} characters, none of the most common passwords, and without your name or e-mail address.",
    SHORTEST=SHORTEST,
)


class BackupForm(BaseForm):
    backup = forms.FileField(
        label=later("Backup"),
        help_text=later("The file from the page “Backup” of another Workshop."),
        error_messages={
            "required": later("Choose a file first."),
            "empty": later("The file is empty."),
        },
    )


class SignupForm(BaseForm):
    name = text_field(later("Name"), later("Enter your name."), max_length=100)
    email = email_field()
    password = password_field("new-password", help_text=PASSWORD_HINT)

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError(
                say("There is already an account with this e-mail address.")
            )
        return email

    def clean_password(self):
        password = self.cleaned_data["password"]
        # Not .cleaned_data: a name that is refused must not be in it either.
        if reason := refusal_of(password, self.data.get("name", ""), self.data.get("email", "")):
            raise forms.ValidationError(reason)
        return password


class LoginForm(BaseForm):
    email = email_field()
    password = password_field("current-password")


def code_field():
    """For six digits or a spare code"""
    attrs = {
        "autocomplete": "one-time-code",
        "inputmode": "text",
        "autocapitalize": "off",
        "spellcheck": "false",
    }
    return forms.CharField(
        label=later("Code"),
        max_length=40,
        widget=forms.TextInput(attrs=attrs),
        error_messages={"required": later("Enter the code.")},
    )


class CodeForm(BaseForm):
    code = code_field()


class NewPasswordForm(BaseForm):
    """With the link for a forgotten password"""

    new_password = password_field("new-password", later("New password"), help_text=PASSWORD_HINT)

    def __init__(self, data=None, *, user):
        super().__init__(data)
        self.user = user

    def clean_new_password(self):
        password = self.cleaned_data["new_password"]
        if reason := refusal_of(password, self.user.name, self.user.email):
            raise forms.ValidationError(reason)
        return password


class ChangePasswordForm(NewPasswordForm):
    old_password = password_field("current-password", later("Old password"))
    field_order = ["old_password", "new_password"]


class ConfirmForm(BaseForm):
    """The password once more, before something important"""

    password = password_field("current-password")


class DeleteForm(BaseForm):
    password_to_delete = password_field("current-password")

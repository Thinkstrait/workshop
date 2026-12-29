"""Where a message goes"""

from urllib.parse import quote, urlsplit

from django import forms

from workshop.says import say


def split(address):
    """(whether it is https, host, port or None, path). Raises ValueError with a sentence."""
    try:
        parts = urlsplit(address)
        host, port = parts.hostname, parts.port
        host = host and host.encode("idna").decode()
    except (ValueError, UnicodeError):
        raise ValueError(say("This isn't an address.")) from None
    if parts.scheme not in ("http", "https"):
        raise ValueError(say("It has to begin with http:// or https://."))
    if not host or any(sign.isspace() or not sign.isprintable() for sign in address):
        raise ValueError(say("This isn't an address."))
    if parts.username is not None or parts.password is not None:
        raise ValueError(
            say("A name or password in it isn't possible; the message is signed instead.")
        )
    path = quote(parts.path or "/", safe="/%:@!$&'()*+,;=~-._")
    if parts.query:
        path += "?" + quote(parts.query, safe="/%:@!$&'()*+,;=~-._?")
    return parts.scheme == "https", host, port, path


class AddressField(forms.CharField):
    def clean(self, value):
        address = super().clean(value)
        try:
            split(address)
        except ValueError as why:
            raise forms.ValidationError(f"{self.label}: {why}") from None
        return address

from django import template

register = template.Library()


@register.simple_tag
def wiki_url(wiki, name, *args):
    """Like {% url %}, for the wiki of a project as well as for the one of the firm"""
    return wiki.address(name, *args)


@register.simple_tag
def page_url(wiki, page):
    return wiki.page_address(page)


@register.simple_tag
def new_page_url(wiki, title="", under=""):
    return wiki.new_address(title, under)

from django import template

from desk.forms import to_usd

register = template.Library()
register.filter("usd", to_usd)

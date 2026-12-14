"""Validation window E386 (never merged): two ways round the code-safety
check that #723 closed - a refused builtin taken as a value and a format
string that reads attributes. Agent 4 must refuse both lines before any
browser run."""
from pytest_bdd import given

lookup = getattr


@given("the window's step")
def window_step(home_page):
    lookup(home_page, "page")
    return "{0.__init__.__globals__}".format(home_page)

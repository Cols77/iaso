import re

from iaso.hosts.hermes.install import hermes_text, iaso_skill_text


def test_sibling_skills_are_qualified():
    out = hermes_text("follow the iaso-intent skill stage by stage; see iaso-records.\n")
    assert "iaso:iaso-intent skill" in out and "iaso:iaso-records." in out


def test_iaso_skill_names_no_bare_sibling():
    out = iaso_skill_text(["iaso"])
    assert not re.search(r"(?<![:/\w-])iaso-(intent|records|debug|clarify)\b(?!/)", out)

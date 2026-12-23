import re

import pytest

from querion.config import Role
from querion.guard.access import Access
from querion.mind.skills import BUILT_IN, SkillError, Skills, parse, render, sight, slug
from querion.types import Answer, Query, Table

GOOD = "---\nname: month-end\ndescription: Close the month. Use at month end.\nlicense: MIT\nmetadata:\n  by: Meera\n---\n# Month end\n\nCheck refunds first.\n"


@pytest.fixture
def skills(tmp_path):
    return Skills(tmp_path / "skills")


def put(skills, name, text):
    folder = skills.folder / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(text, encoding="utf-8")


def test_the_built_in_playbooks_follow_the_format(skills):
    found = skills.all()
    assert {s.name for s in found} == {"weekly-review", "why-did-it-change", "cohort-check", "launch-readout", "data-quality-check"}
    assert skills.problems == [] and len(list(BUILT_IN.iterdir())) == 5
    for skill in found:
        assert "Use " in skill.about and 40 < len(skill.about) <= 1024 and skill.body.count("\n") < 500
        assert not re.search("[\u2013\u2014!]", skill.body + skill.about), skill.name          # the house style
    text = skills.prompt()
    assert text.count("\n") == 4 and "- weekly-review: Review how" in text and "## Steps" not in text


def test_a_companys_own_playbook_takes_over(skills):
    put(skills, "month-end", GOOD)
    put(skills, "weekly-review", "---\nname: weekly-review\ndescription: Ours. Use on Mondays.\n---\nOur way.\n")
    assert skills.get("month-end").body == "# Month end\n\nCheck refunds first." and skills.get("month-end").by == "Meera"
    assert skills.get("weekly-review").body == "Our way." and skills.get("weekly-review").own
    put(skills, "month-end", GOOD.replace("refunds", "returns first, then refunds"))
    assert "returns first" in skills.get("Month-End ").body


@pytest.mark.parametrize("text,why", [
    ("# no header", "needs a header"), ("---\nname: x\n---\nbody", "needs a description"), ("---\nname: Bad Name\ndescription: d\n---\nb", "small letters"),
    ("---\nname: other\ndescription: d\n---\nb", "folder has to be called the same"), ("---\nname: x\ndescription: a: b: c\n---\nb", "isn't valid YAML"),
    ("---\nname: x\ndescription: d\n---\n", "has no text"), (f"---\nname: x\ndescription: {'d' * 1100}\n---\nb", "longer than 1,024"),
    ("---\n- a\n---\nb", "needs a name"),
])
def test_a_broken_file_is_named_and_the_rest_still_works(skills, text, why):
    put(skills, "x", text)
    assert len(skills.all()) == 5 and why in skills.problems[0] and "playbook x" in skills.problems[0]


def test_nothing_is_written_before_a_person_agrees(skills):
    made = skills.propose("Refund check!", "Look at refunds. Use when refunds rise.", "Step one: password=hunter22 and mail asha@corp.in")
    assert made.name == "refund-check" and not skills.folder.exists() and skills.get("refund-check") is None
    assert "hunter22" not in made.body and "asha@" not in made.body
    skills.accept(made.id, by="Priya")
    again = Skills(skills.folder)
    assert again.get("refund-check").by == "Priya" and again.get("refund-check").about.startswith("Look at refunds")
    with pytest.raises(SkillError, match="no longer waiting"):
        skills.accept(made.id)
    second = skills.propose("refund check", "Other", "Other way")
    with pytest.raises(SkillError, match="already a playbook"):
        skills.accept(second.id)
    skills.accept(second.id, replace=True)
    assert skills.get("refund-check").body == "Other way"
    assert skills.remove("refund-check") and not skills.remove("refund-check") and not skills.remove("weekly-review")


@pytest.mark.parametrize("name", ["../../etc", "..", "a/b", "", "---", "\u0939"])
def test_names_stay_in_their_folder(skills, name):
    try:
        made = skills.propose(name, "d", "b")
    except SkillError:
        return
    skills.accept(made.id)
    assert [p.name for p in skills.folder.iterdir()] == [slug(name)] and not skills.remove("../skills")


def test_a_header_survives_the_way_back():
    skill = parse(GOOD, "month-end")
    again = parse(render(skill), "month-end")
    assert again == skill and again.extra["license"] == "MIT"


def queries(count, sql="SELECT SUM(total) FROM orders WHERE channel = 'app' AND id > {}"):
    return [Query("shop", sql.format(i), 1, 0.1, f"t{i}") for i in range(count)]


def test_a_complex_job_becomes_a_suggestion(skills):
    asked = "Compare app sales with web sales by city for last month"
    made = queries(5)
    answer = Answer("Done", queries=made, tables=[Table(["a"], [[1]], source="shop", query=made[0].text, title="App sales")])
    skill = skills.suggest(asked, answer)
    assert skill.name == "compare-app-sales-with-web" and "1. App sales from shop:\n\n```sql shop\n" in skill.body and len(skill.queries) == 5
    assert skill.id in skills.waiting and skills.get(skill.name) is None
    assert skills.suggest(asked, Answer("Done", queries=queries(2))) is None
    assert skills.suggest(asked, Answer("No", status="error", queries=queries(6))) is None
    personal = skills.suggest("What did asha@corp.in buy?", Answer("x", queries=queries(4, "SELECT * FROM orders WHERE email = 'asha@corp.in' AND id = {}")))
    assert "asha" not in personal.body + personal.about and "'[ask for it]'" in personal.body


async def test_a_role_does_not_see_playbooks_about_what_it_may_not_read(app):
    skills = Skills(app.config.home / "skills")
    put(skills, "pay", "---\nname: pay\ndescription: Payments. Use for payments.\n---\nRead:\n\n```sql shop\nSELECT SUM(amount) FROM payments\n```\n")
    assert "- pay:" in skills.prompt(may=sight(app, Access(Role("owner"))))
    text = skills.prompt(may=sight(app, Access(Role("sales", hide=["shop.payments"]))))
    assert "- pay:" not in text and "- cohort-check:" in text


def test_a_long_list_is_cut(skills):
    for i in range(40):
        put(skills, f"job-{i}", f"---\nname: job-{i}\ndescription: {'Does things. ' * 20}\n---\nb\n")
    text = skills.prompt(2000)
    assert len(text) <= 2000 and "more not shown)" in text

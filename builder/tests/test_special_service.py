"""One-off bulletins for services that are not on a Sunday (Christmas Eve, Maundy Thursday)."""
import os

import pytest
from fastapi.testclient import TestClient

from builder.pipeline import forms, parse as parsemod, render, week as weekmod

NAME = "Christmas Eve Candlelight Service"
ROSTER = {"assisting_elder": "Dr. John Shipp", "greeters": "Someone Else"}


def special_week():
    return weekmod.scaffold("2026-12-24", serve=ROSTER, calendar=[], special=NAME)


def test_scaffold_names_the_service_and_leaves_serve_for_typing():
    w = special_week()
    weekmod.validate(w)
    assert w["kind"] == "special" and weekmod.is_special(w)
    assert weekmod.subtitle(w) == NAME
    assert w["serve"] == {}                       # never the roster row
    sunday = weekmod.scaffold("2026-12-27", serve=ROSTER)
    assert sunday["kind"] == "sunday" and sunday["serve"] == ROSTER
    assert weekmod.with_defaults({"date": "2026-11-01", "liturgy": {"items": []}, "sermon": {}})["kind"] == "sunday"  # older files


FORM = {"sermon_title": "", "sermon_scripture": "", "sermon_preacher": "", "subtitle_override": NAME, "welcome_variant": "regular",
        "pew_bible_page": "", "flowers_given": "", "calendar_lines": "", "serve_assisting_elder": "Typed By Hand"}


def test_form_lets_a_special_service_go_without_a_sermon():
    w = forms.form_to_week(special_week(), FORM)
    assert w["sermon"]["title"] == "" and w["sermon"]["missing"] and w["serve"] == {"assisting_elder": "Typed By Hand"}
    with pytest.raises(ValueError, match="Sermon title"):
        forms.form_to_week(weekmod.scaffold("2026-12-27"), FORM)


def test_render_without_a_sermon_or_servers(store):
    w = special_week()
    booklet, scroll = render.render_print(w, store), render.render_scroll(w, store)
    assert NAME in booklet and NAME in scroll and "December 24, 2026" in booklet
    for html in (booklet, scroll):
        assert ">Those Who Serve Today<" not in html and ">Sermon Notes<" not in html
    assert ">Notes</h2>" in booklet
    w["serve"] = {"ushers": "Typed By Hand"}
    w["sermon"].update(title="Light in the Darkness", scripture="John 1:1–14")
    booklet, scroll = render.render_print(w, store), render.render_scroll(w, store)
    for html in (booklet, scroll):
        assert ">Those Who Serve Today<" in html and "Typed By Hand" in html and ">Sermon Notes<" in html and "Light in the Darkness" in html


def test_parse_follows_the_document_for_a_special_service(store, monkeypatch):
    seen = {}

    def fake_complete(job, *, system, messages, **kw):
        seen["user"] = messages[0]["content"]
        return {}

    answer = {"liturgy": {"items": [{"id": "prelude", "type": "plain", "title": "The Prelude"},
                                    {"id": "lesson-1", "type": "reading", "title": "First Lesson", "ref": "Isaiah 9:2-7"}], "notes": []},
              "sermon": {"title": "", "scripture": "", "preacher": "Rev. Waring Porter", "intro": [], "points": [], "missing": True},
              "special": {"communion": False, "canvass": False}, "flags": []}
    monkeypatch.setattr(parsemod.model, "complete", fake_complete)
    monkeypatch.setattr(parsemod.model, "json_of", lambda resp: dict(answer))
    monkeypatch.setattr(parsemod.model, "Job", lambda *a, **k: type("J", (), {"id": "x", "calls": 1, "cost": 0.0, "log_lines": []})())
    raw = parsemod.parse_documents("2026-12-24", "Prelude\nFirst Lesson: Isaiah 9:2-7", None, store=store, example=None, special=NAME)
    assert NAME in seen["user"] and "Thursday, December 24, 2026" in seen["user"] and "Sunday: " not in seen["user"]
    raw.pop("_job")
    res = parsemod.postprocess("2026-12-24", raw, store, special=True)
    assert [it["id"] for it in res["liturgy"]["items"]] == ["prelude", "lesson-1"]      # no Greetings & Announcements added
    assert res["sermon"]["missing"] and not [f for f in res["flags"] if f["where"] in ("sermon", "pew_bible_page")]
    assert "greetings" in [it["id"] for it in parsemod.postprocess("2026-12-27", dict(answer, sermon=dict(answer["sermon"])), store)["liturgy"]["items"]]


@pytest.fixture()
def client(tmp_var, store, monkeypatch, tmp_path):
    os.environ.setdefault("SESSION_SECRET", "test-secret")
    os.environ.pop("RESEND_API_KEY", None)
    from builder import config
    from builder.app import main
    monkeypatch.setattr(config, "BULLETINS_DIR", tmp_path / "bulletins")
    (tmp_path / "bulletins").mkdir()
    main._store = store
    c = TestClient(main.app, follow_redirects=False)
    store.add_user("special@example.com", None, "editor")
    c.get(f"/auth/{store.create_magic_link(store.user_by_email('special@example.com')['id'])}")
    return c


def test_dashboard_starts_a_special_service_on_any_day_but_sunday(client, store):
    store.upsert_roster("2026-12-24", {"assisting_elder": "From The Roster"})
    html = client.get("/").text
    assert "Start a special service" in html and 'type="date"' in html
    r = client.post("/weeks/new", data={"date": "2026-12-27", "special": NAME})
    assert r.headers["location"].startswith("/?m=Not+started") and not weekmod.week_path("2026-12-27").exists()
    r = client.post("/weeks/new", data={"date": "2026-12-24", "special": f"  {NAME} "})
    assert r.headers["location"] == "/weeks/2026-12-24"
    w = weekmod.load_week("2026-12-24")
    assert w["kind"] == "special" and w["subtitle_override"] == NAME and w["serve"] == {}
    page = client.get("/weeks/2026-12-24").text
    assert "Thursday, December 24, 2026" in page and "special service" in page and "Details for this service" in page
    assert "Refresh from roster" not in page and "Friday Email" not in page and 'name="sermon_title" value="" >' in page
    assert client.post("/weeks/2026-12-24/refresh/serve").status_code == 400
    r = client.post("/weeks/2026-12-24/form", data=FORM)
    assert "Saved" in r.headers["location"] and weekmod.load_week("2026-12-24")["serve"] == {"assisting_elder": "Typed By Hand"}
    dash = client.get("/").text
    assert "Thursday, December 24, 2026" in dash and "/weeks/2026-12-24/email" not in dash
    # the Sunday form is unchanged: roster row pulled in
    store.upsert_roster("2027-01-03", {"assisting_elder": "From The Roster"})
    client.post("/weeks/new", data={"date": "2027-01-03"})
    w = weekmod.load_week("2027-01-03")
    assert w["kind"] == "sunday" and w["serve"].get("assisting_elder") == "From The Roster"

import tomllib

import pytest
from click.testing import CliRunner

from conftest import add_post, fake_editor, have_hugo, have_ox_hugo
from myweb import artifacts, authoring, deploy, docs, editor, fileitems, hugo
from myweb.cli import cli


@pytest.fixture
def run(site, tmp_path, monkeypatch):
    """Run "myweb create" in SITE, with EDITOR running a script (default none)."""
    conf = tmp_path / "config.toml"
    conf.write_text(f'site = "{site}"\n')

    def go(*args, edit=None):
        monkeypatch.setenv("EDITOR", fake_editor(tmp_path, edit) if edit else "false")
        return CliRunner().invoke(cli, ["-c", str(conf), "create", *args])

    return go


def made(path):
    return tomllib.loads(path.read_text())


def test_skeleton_has_every_attribute_and_parses_back():
    kind = docs.KIND
    text = fileitems.skeleton(kind, {"title": "T", "authors": ["A", "B"], "date": "2026-11-30", "file": "x.pdf"}, "New.")
    data = tomllib.loads(text)
    assert set(data) == {f.key for f in kind.fields}
    assert data["title"] == "T" and data["authors"] == ["A", "B"] and str(data["date"]) == "2026-11-30"
    assert data["summary"] == "" and data["tags"] == [] and data["draft"] is False
    # Blank values are left out.
    assert fileitems.parse(kind, text, "x.pdf") == {
        "title": "T", "authors": ["A", "B"], "date": "2026-11-30", "file": "x.pdf"}


@pytest.mark.parametrize("text, why", [
    ("colour = 'red'", "unknown attribute colour"),
    ('tags = "a, b"', "list of strings"),
    ('date = "soon"', "YYYY-MM-DD"),
    ('visibility = "secret"', "one of public"),
    ('file = "other.pdf"', "must be x.pdf"),
    ("title = ", "not TOML"),
])
def test_parse_refuses(text, why):
    with pytest.raises(fileitems.ItemError, match=why):
        fileitems.parse(docs.KIND, text, "x.pdf")


def test_new_artifact_edits_skeleton(run, site, tmp_path):
    page = tmp_path / "some-new-artifact.html"
    page.write_text("<html>hi</html>")
    seen = tmp_path / "seen"
    out = run("artifact", str(page), "-t", "dune", "--title", "Given",
              edit=f'cp "$1" {seen}; sed -i \'s/^summary = ""/summary = "Edited."/; s/^tags = .*/tags = ["dune", "more"]/\' "$1"')
    assert out.exit_code == 0, out.output
    shown = tomllib.loads(seen.read_text())
    assert shown["title"] == "Given" and shown["tags"] == ["dune"] and shown["entry"] == page.name
    assert shown["summary"] == ""  # blank where unknown
    toml = site / "artifacts/some-new-artifact" / artifacts.META
    assert out.output.strip() == str(toml)
    assert made(toml) | {"date": ""} == {
        "title": "Given", "date": "", "summary": "Edited.", "tags": ["dune", "more"],
        "entry": "some-new-artifact.html", "origin": str(page)}
    assert (toml.parent / page.name).read_text() == "<html>hi</html>"
    (art,) = artifacts.load(site / "artifacts")
    assert art.entry == page.name and art.meta.tags == ["dune", "more"]


def test_new_doc_domain_and_no_edit(run, site, tmp_path):
    pdf = tmp_path / "Field Response.pdf"
    pdf.write_bytes(b"%PDF")
    out = run("doc", str(pdf), "--no-edit", "--domain", "dune", "--author", "A. Person",
              "--visibility", "protected", "--access", "dune", "--date", "2026-01-02")
    assert out.exit_code == 0, out.output  # the editor, "false", was not run
    toml = site / "docs/dune/field-response" / docs.META
    assert made(toml) == {
        "date": __import__("datetime").date(2026, 1, 2), "authors": ["A. Person"],
        "file": "Field Response.pdf", "origin": str(pdf), "visibility": "protected", "access": "dune"}
    assert (toml.parent / pdf.name).read_bytes() == b"%PDF"
    (doc,) = docs.load(site / "docs")
    assert doc.group == "dune" and doc.meta.access == "dune" and doc.meta.title == "dune/field-response"


def test_no_editor_when_all_given(run, tmp_path):
    page = tmp_path / "a.html"
    page.write_text("x")
    everything = ["--title", "T", "--summary", "S", "-t", "x", "--audience", "work", "--visibility", "public",
                  "--access", "r", "--draft", "--date", "2026-01-02"]
    assert run("artifact", str(page), *everything).exit_code == 0  # EDITOR=false would fail
    assert run("artifact", str(page), "--slug", "b", *everything[:-4]).exit_code != 0


def test_edit_again_after_a_mistake(run, site, tmp_path):
    page = tmp_path / "a.html"
    page.write_text("x")
    count = tmp_path / "count"
    script = (f'echo >> {count}; if [ "$(wc -l < {count})" = 1 ]; then sed -i \'s/^visibility = .*/visibility = "secret"/\' "$1"; '
              f'else grep -c "^{editor.ERROR_MARK}" "$1" >> {tmp_path}/errors; sed -i \'/^# ERROR/d; s/^visibility = .*/visibility = "unlisted"/\' "$1"; fi')
    out = run("artifact", str(page), edit=script)
    assert out.exit_code == 0, out.output
    assert (tmp_path / "errors").read_text().strip() == "2"
    assert made(site / "artifacts/a" / artifacts.META)["visibility"] == "unlisted"


def test_giving_up_adds_nothing(run, site, tmp_path):
    page = tmp_path / "a.html"
    page.write_text("x")
    out = run("artifact", str(page), edit="exit 3")
    assert out.exit_code == 1 and "exited 3" in out.output
    # Saving unchanged after being told what is wrong is giving up.
    script = f'if [ -e {tmp_path}/once ]; then exit 0; fi; touch {tmp_path}/once; echo "bogus = 1" >> "$1"'
    out = run("artifact", str(page), edit=script)
    assert out.exit_code == 1 and "gave up" in out.output
    assert not (site / "artifacts").exists()


def test_new_refusals(run, site, tmp_path):
    page = tmp_path / "a.html"
    page.write_text("x")
    assert run("artifact", str(page), "--no-edit").exit_code == 0
    again = run("artifact", str(page), "--no-edit")
    assert again.exit_code == 1 and "already exists" in again.output
    inside = run("artifact", str(page), "--no-edit", "-D", "a")
    assert inside.exit_code == 1 and "inside artifact" in inside.output
    assert "is not a file" in run("doc", str(tmp_path), "--no-edit").output
    assert "--author not for artifacts" in run("artifact", str(page), "--slug", "z", "--no-edit", "--author", "A").output
    assert "--audience not for org items" in run("posts", "A title", "--audience", "work").output
    assert "--message not for docs" in run("doc", str(page), "-m", "text").output
    assert "unknown taxon" in run("nonesuch", "A title").output


def test_taxa_still_take_titles(run, site):
    out = run("posts", "A title", "--no-edit")
    assert out.exit_code == 0 and (site / "content/posts/a-title/a-title.org").exists()
    out = run("posts", "Dated", "--date", "2026-01-02", "--slug", "d", "--no-edit")
    assert out.exit_code == 0 and "2026-01-02" in (site / "content/posts/d/d.org").read_text()


def test_new_org_item_opens_its_source(run, site, tmp_path):
    out = run("post", "A title", edit=f'echo "$1" > {tmp_path}/seen')
    source = site / "content/posts/a-title/a-title.org"
    assert out.exit_code == 0 and out.output.strip() == str(source), out.output
    assert (tmp_path / "seen").read_text().strip() == str(source)


def test_org_item_summary(run, site):
    def text(slug, *args):
        out = run("post", slug, "--no-edit", *args)
        assert out.exit_code == 0, out.output
        return (site / f"content/posts/{slug}/{slug}.org").read_text()

    # No place for it in the archetype: it goes before the body.
    assert text("a", "--summary", "About $x.", "-m", "More.").endswith("\n\nAbout $x.\n\n#+hugo: more\n\nMore.\n")
    arch = site / "archetypes/default.org"
    for place in ("Summary sentence.", "$summary"):
        arch.write_text(f"#+title: $title\n\n{place}\n\n#+hugo: more\n\n$body\n")
        slug = "b" if place[0] == "S" else "c"
        assert "\n\nAbout.\n\n#+hugo: more\n\nMore.\n" in text(slug, "--summary", "About.", "-m", "More.")
        assert "\n\nSummary sentence.\n\n#+hugo: more\n" in text(slug * 2)


def test_plural_taxon_names(run, site, tmp_path):
    page = tmp_path / "a.html"
    page.write_text("x")
    assert run("artifacts", str(page), "--no-edit").exit_code == 0
    assert (site / "artifacts/a" / artifacts.META).exists()


@pytest.mark.emacs
@pytest.mark.hugo
@pytest.mark.skipif(not (have_hugo() and have_ox_hugo()), reason="needs hugo and ox-hugo")
def test_build_docs(hugo_site, tmp_path):
    cfg = hugo_site
    add_post(cfg, "p")
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF-1")
    for name, extra in (("paper", {}), ("secret", {"visibility": "protected"}), ("mine", {"audience": "personal"})):
        authoring.new_file(cfg, "doc", pdf, {"title": f"Doc {name}", "summary": f"About {name}.",
                                              "authors": ["A. Person"], **extra}, slug=name, edit=False)
    dest = tmp_path / "www"
    result = deploy.deploy(cfg, cfg.target("all"), dest=dest)
    assert not result.warnings
    assert (dest / "docs/paper/paper.pdf").read_bytes() == b"%PDF-1"
    assert not (dest / "docs/paper" / docs.META).exists()
    page = (dest / "docs/paper/index.html").read_text()
    assert "About paper." in page  # the summary is the body; the theme shows the rest
    listing = (dest / "docs/index.html").read_text()
    assert "/~me/docs/paper/" in listing and "Doc paper" in listing and "secret" not in listing
    assert "Require valid-user" in (dest / "docs/secret/.htaccess").read_text()
    assert (dest / "docs/secret/paper.pdf").exists()

    deploy.deploy(cfg, cfg.target("personal"), dest=tmp_path / "p")
    assert (tmp_path / "p/docs/mine/paper.pdf").exists()
    assert not (tmp_path / "p/docs/secret").exists()
    assert {d.dest for d, _ in hugo.plan(cfg, cfg.target("personal")).docs_excluded} == {"secret"}

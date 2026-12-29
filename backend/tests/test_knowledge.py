"""Knowledge engine: parsers and their fallback, chunking, RRF, uploads (path safety),
linked folders and the Obsidian vault (change detection), indexing jobs, hybrid search
with citations, and the private-space boundary for cloud and MCP callers."""

import asyncio
import os
import shutil
import sqlite3
import unicodedata
import zipfile
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fakes import EmbedderFactory, FakeEmbedder, FakeParser
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from test_agents import provider, space
from test_os import portal, spaces_by_slug, tool

from argos import knowledge, parsers, services
from argos.config import Settings
from argos.main import create_app
from argos.models import KnowledgeChunk, KnowledgeSource, Task
from argos.parsers import DefaultParser, Parsed, ParseError, Section, builtin_parse, chunk
from argos.tools import SearchKnowledgeArgs, ToolContext, search_knowledge

API = "/api/v1"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"


# Sample files ------------------------------------------------------------------------------


def make_docx(path: Path) -> Path:
    def para(text: str, style: str | None = None) -> str:
        props = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        return f"<w:p>{props}<w:r><w:t>{text}</w:t></w:r></w:p>"

    body = (
        para("운영체제 정리", "Title")
        + para("스케줄링", "Heading1")
        + para("라운드 로빈은 시간 할당량마다 프로세스를 바꾼다.")
        + para("메모리", "Heading1")
        + para("페이징은 고정 크기 프레임을 쓴다.")
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(
            "word/document.xml", f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>'
        )
    return path


def make_pptx(path: Path) -> Path:
    def slide(*lines: str) -> str:
        paras = "".join(f"<a:p><a:r><a:t>{line}</a:t></a:r></a:p>" for line in lines)
        tree = f"<p:cSld><p:spTree>{paras}</p:spTree></p:cSld>"
        return f'<p:sld xmlns:p="urn:p" xmlns:a="{A}">{tree}</p:sld>'

    with zipfile.ZipFile(path, "w") as z:
        z.writestr(
            "ppt/slides/slide2.xml", slide("교착 상태", "네 가지 조건이 모두 성립해야 한다.")
        )
        z.writestr("ppt/slides/slide1.xml", slide("동기화", "세마포어와 뮤텍스"))
    return path


def make_xlsx(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{S}" xmlns:r="{R}"><sheets>'
            '<sheet name="성적" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" '
            'Target="worksheets/sheet1.xml" Type="t"/></Relationships>',
        )
        z.writestr("xl/sharedStrings.xml", f'<sst xmlns="{S}"><si><t>중간고사</t></si></sst>')
        z.writestr(
            "xl/worksheets/sheet1.xml",
            f'<worksheet xmlns="{S}"><sheetData><row><c t="s"><v>0</v></c><c><v>87</v></c>'
            "</row></sheetData></worksheet>",
        )
    return path


def make_pdf(path: Path, pages: list[str]) -> Path:
    """A real (tiny) PDF with one line of ASCII text per page."""
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>"]
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, line in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 720 Td ({line}) Tj ET".encode()
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + 2 * i} 0 R "
            "/Resources << /Font << /F1 3 0 R >> >> >>".encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    path.write_bytes(bytes(out))
    return path


# Parsers and chunking ------------------------------------------------------------------------


def test_builtin_parsers_keep_pages_and_sections(tmp_path: Path) -> None:
    docx = builtin_parse(make_docx(tmp_path / "os.docx"))
    assert docx.parser == "ooxml"
    assert [(s.heading, s.text) for s in docx.sections] == [
        ("스케줄링", "라운드 로빈은 시간 할당량마다 프로세스를 바꾼다."),
        ("메모리", "페이징은 고정 크기 프레임을 쓴다."),
    ]
    pptx = builtin_parse(make_pptx(tmp_path / "deck.pptx"))
    assert [(s.page, s.heading) for s in pptx.sections] == [(1, "동기화"), (2, "교착 상태")]
    assert pptx.page_count == 2
    xlsx = builtin_parse(make_xlsx(tmp_path / "grades.xlsx"))
    assert [(s.heading, s.text) for s in xlsx.sections] == [("성적", "중간고사\t87")]
    pdf = builtin_parse(make_pdf(tmp_path / "paper.pdf", ["Round robin scheduling", "Paging"]))
    assert pdf.parser == "pypdf" and pdf.page_count == 2
    assert [(s.page, s.text.strip()) for s in pdf.sections] == [
        (1, "Round robin scheduling"),
        (2, "Paging"),
    ]
    md = tmp_path / "note.md"
    md.write_text(
        "---\ntags: [os]\n---\n# 강의 노트\n서론\n```\n# not a heading\n```\n## 세부\n본문\n"
    )
    parsed = builtin_parse(md)
    assert parsed.title == "강의 노트"
    assert [(s.heading, s.text) for s in parsed.sections] == [
        ("강의 노트", "서론\n```\n# not a heading\n```"),
        ("세부", "본문"),
    ]
    legacy = tmp_path / "old.txt"
    legacy.write_bytes("한글 메모".encode("cp949"))
    assert builtin_parse(legacy).sections[0].text == "한글 메모"


def test_docling_is_used_when_present_and_falls_back_when_it_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("argos.parsers.docling_available", lambda: False)
    assert DefaultParser().docling is False  # not installed: built-in parsers only

    class Broken:
        def parse(self, path: Path) -> Parsed:
            raise RuntimeError("model download failed")

    class Works:
        def parse(self, path: Path) -> Parsed:
            return Parsed("docling", [Section("표 1", page=3, heading="결과")], page_count=9)

    docx = make_docx(tmp_path / "os.docx")
    parser = DefaultParser(use_docling=False)
    parser._docling = Broken()  # pyright: ignore[reportPrivateUsage]
    assert parser.parse(docx).parser == "ooxml"
    parser._docling = Works()  # pyright: ignore[reportPrivateUsage]
    assert parser.parse(docx).parser == "docling"
    md = tmp_path / "a.md"
    md.write_text("# 제목\n본문")
    assert parser.parse(md).parser == "text"  # Markdown never goes through Docling


def test_chunks_stay_within_a_section_and_overlap() -> None:
    long = "\n\n".join(f"문단 {i} " + "가나다라 " * 40 for i in range(6))
    pieces = chunk([Section(long, page=1, heading="A"), Section("짧은 글", page=2, heading="B")])
    assert all(len(p.content) <= 900 for p in pieces)
    assert [p.page for p in pieces][-1] == 2 and pieces[-1].content == "짧은 글"
    first, second = pieces[0], pieces[1]
    assert first.section == second.section == "A"
    assert first.content[-40:].split()[-1] in second.content[:200]  # overlap carried over


def test_rrf_puts_items_both_searches_found_first() -> None:
    scores = knowledge.rrf(["a", "b", "c"], ["c", "d"])
    assert max(scores, key=lambda k: scores[k]) == "c"
    assert scores["a"] > scores["b"] == scores["d"]  # same rank, same share
    assert knowledge.fts_query('운영체제 "or" x 스케줄') == '"운영체제" OR "스케줄"'
    assert knowledge.fts_query("os ab") is None


# The engine -----------------------------------------------------------------------------------


@pytest.fixture
def outside(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Folders to link: outside Argos's data folder (tmp_path), under the allowed root."""
    return tmp_path_factory.mktemp("docs")


@pytest.fixture
def knowledge_app(settings: Settings, outside: Path) -> Iterator[tuple[Any, TestClient]]:
    settings.knowledge_roots = [outside]
    settings.knowledge_max_upload_mb = 1
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        app.state.embedder_factory = EmbedderFactory()
        yield app, client


def upload(client: TestClient, space_id: str, name: str, body: bytes) -> Any:
    return client.post(f"{API}/spaces/{space_id}/files", params={"name": name}, content=body)


def index(client: TestClient, **params: Any) -> dict[str, Any]:
    response = client.post(f"{API}/knowledge/index", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def docs(client: TestClient, space_id: str) -> dict[str, dict[str, Any]]:
    body = client.get(f"{API}/spaces/{space_id}/knowledge").json()
    return {d["rel_path"]: d for d in body["docs"]}


def use_embeddings(client: TestClient) -> None:
    local = provider(client, "ollama", "qwen3")
    body = {"embedding_provider_id": local["id"], "embedding_model": "qwen3"}
    response = client.put(f"{API}/knowledge/settings", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["status"]["embedder"] == "ready"


def test_uploads_are_indexed_as_a_job_and_found_with_citations(
    knowledge_app: tuple[Any, TestClient], tmp_path: Path
) -> None:
    _, client = knowledge_app
    use_embeddings(client)
    os_space = space(client, "os")
    note = (
        "# 운영체제\n## 스케줄링\n라운드 로빈 스케줄링은 시간 할당량을 쓴다.\n"
        "## 메모리\n페이징과 세그먼트"
    )
    assert upload(client, os_space["id"], "강의.md", note.encode()).status_code == 201
    docx = make_docx(tmp_path / "x.docx").read_bytes()
    assert upload(client, os_space["id"], "정리.docx", docx).status_code == 201
    index(client)

    found = docs(client, os_space["id"])
    assert {k: (v["status"], v["parser"]) for k, v in found.items()} == {
        "강의.md": ("ready", "text"),
        "정리.docx": ("ready", "ooxml"),
    }
    assert found["강의.md"]["chunk_count"] == 2 and found["강의.md"]["embed_model"] == "qwen3"
    jobs = client.get(f"{API}/jobs", params={"kind": "indexing"}).json()
    assert jobs and any("강의.md · 완료" in line for job in jobs for line in job["log"])

    hits = client.get(f"{API}/knowledge/search", params={"q": "라운드 로빈 스케줄링"}).json()
    top = hits[0]
    assert (top["rel_path"], top["section"]) in {("강의.md", "스케줄링"), ("정리.docx", "스케줄링")}
    assert set(top["matched"]) == {"lexical", "semantic"}
    assert "라운드 로빈" in top["snippet"]
    # Two-letter words: below trigram's reach, matched with LIKE.
    assert client.get(f"{API}/knowledge/search", params={"q": "페이"}).json()


def test_upload_names_never_leave_the_uploads_folder(
    knowledge_app: tuple[Any, TestClient], settings: Settings, outside: Path
) -> None:
    _, client = knowledge_app
    target = space(client, "safe")
    for name, code in [
        ("../evil.md", "file_name"),
        ("a/b.md", "file_name"),
        ("..\\x.md", "file_name"),
        ("..", "file_name"),
        (".hidden.md", "file_name"),
        ("virus.exe", "file_type"),
    ]:
        response = upload(client, target["id"], name, b"x")
        assert response.status_code == 422 and response.json()["code"] == code, name
    too_big = upload(client, target["id"], "big.txt", b"x" * (1024 * 1024 + 1))
    assert too_big.status_code == 422 and too_big.json()["code"] == "file_too_large"
    first = upload(client, target["id"], "같은.txt", b"one").json()
    second = upload(client, target["id"], "같은.txt", b"two").json()
    assert (first["rel_path"], second["rel_path"]) == ("같은.txt", "같은 (2).txt")
    folder = knowledge.uploads_dir(settings, target["id"])
    assert sorted(p.name for p in folder.iterdir()) == ["같은 (2).txt", "같은.txt"]
    assert not (settings.data_dir / "evil.md").exists()

    # An uploads folder replaced by a symlink to elsewhere is refused.
    other = space(client, "linked")
    escape = knowledge.uploads_dir(settings, other["id"])
    escape.parent.mkdir(parents=True)
    escape.symlink_to(outside, target_is_directory=True)
    refused = upload(client, other["id"], "a.txt", b"x")
    assert refused.status_code == 403 and refused.json()["code"] == "file_path"
    assert not list(outside.iterdir())

    # Deleting an upload removes the file and the document.
    assert client.delete(f"{API}/knowledge/docs/{first['id']}").status_code == 204
    assert sorted(p.name for p in folder.iterdir()) == ["같은 (2).txt"]


def test_linked_folders_follow_file_changes_read_only(
    knowledge_app: tuple[Any, TestClient], settings: Settings, outside: Path, tmp_path: Path
) -> None:
    _, client = knowledge_app
    notes = outside / "notes"
    (notes / "sub").mkdir(parents=True)
    (notes / ".git").mkdir()
    (notes / "a.md").write_text("# 알고리즘\n동적 계획법 정리")
    (notes / "sub" / "b.txt").write_text("그래프 탐색 BFS")
    (notes / ".git" / "c.md").write_text("숨은 파일")
    (notes / "skip.bin").write_bytes(b"\0")
    secret = tmp_path / "secret.md"  # outside the linked folder
    secret.write_text("밖의 비밀")
    (notes / "link.md").symlink_to(secret)
    target = space(client, "algo")

    for path, status, code in [
        ("relative/path", 422, "folder_path"),
        (str(outside / "missing"), 422, "folder_missing"),
        (str(tmp_path), 403, "folder_root"),
    ]:
        response = client.post(f"{API}/spaces/{target['id']}/folders", json={"path": path})
        assert (response.status_code, response.json()["code"]) == (status, code), path
    settings.knowledge_roots = [outside, tmp_path]
    data = client.post(f"{API}/spaces/{target['id']}/folders", json={"path": str(tmp_path)})
    assert data.status_code == 403 and data.json()["code"] == "folder_data"
    linked = client.post(f"{API}/spaces/{target['id']}/folders", json={"path": str(notes)})
    assert linked.status_code == 201
    index(client)
    assert sorted(docs(client, target["id"])) == ["a.md", "sub/b.txt"]

    before = docs(client, target["id"])["a.md"]
    os.utime(notes / "a.md", (1, 1))  # touched, same content: no re-index
    index(client)
    assert docs(client, target["id"])["a.md"]["indexed_at"] == before["indexed_at"]
    (notes / "a.md").write_text("# 알고리즘\n분할 정복 정리")
    (notes / "sub" / "b.txt").unlink()
    index(client)
    after = docs(client, target["id"])
    assert sorted(after) == ["a.md"] and after["a.md"]["indexed_at"] != before["indexed_at"]
    assert client.get(f"{API}/knowledge/search", params={"q": "분할 정복"}).json()
    assert not client.get(f"{API}/knowledge/search", params={"q": "동적 계획법"}).json()

    source = client.get(f"{API}/spaces/{target['id']}/knowledge").json()["sources"][0]
    assert client.delete(f"{API}/knowledge/sources/{source['id']}").status_code == 204
    assert docs(client, target["id"]) == {}
    assert (notes / "a.md").exists()  # read only: the user's files stay
    doc_delete = client.delete(f"{API}/knowledge/docs/{before['id']}")
    assert doc_delete.status_code == 404


def test_obsidian_vault_is_linked_from_settings(
    knowledge_app: tuple[Any, TestClient], outside: Path
) -> None:
    app, client = knowledge_app
    vault = outside / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    (vault / ".obsidian" / "workspace.md").write_text("설정")
    (vault / "Daily").mkdir()
    (vault / "Daily" / "2026-12-06.md").write_text("---\ntags: [log]\n---\n# 오늘\n회고 작성")
    response = client.put(f"{API}/knowledge/obsidian", json={"path": str(vault)})
    assert response.status_code == 200 and response.json()["obsidian"]["path"] == str(vault)
    index(client)
    personal = spaces_by_slug(client)["personal"]["id"]
    found = docs(client, personal)
    assert list(found) == ["Daily/2026-12-06.md"]
    assert found["Daily/2026-12-06.md"]["source_type"] == "obsidian"
    linked_doc = found["Daily/2026-12-06.md"]["id"]
    refused = client.delete(f"{API}/knowledge/docs/{linked_doc}")
    assert refused.status_code == 409 and refused.json()["code"] == "not_upload"

    app.state.knowledge.parser = FakeParser()  # a deterministic parser for the re-index
    index(client, force=True)
    assert docs(client, personal)["Daily/2026-12-06.md"]["parser"] == "fake"

    cleared = client.put(f"{API}/knowledge/obsidian", json={"path": ""})
    assert cleared.json()["obsidian"] is None and docs(client, personal) == {}


def test_a_broken_file_is_an_error_on_its_document_only(
    knowledge_app: tuple[Any, TestClient],
) -> None:
    _, client = knowledge_app
    target = space(client, "broken")
    upload(client, target["id"], "깨짐.pdf", b"%PDF-1.4 not really")
    upload(client, target["id"], "멀쩡.md", "# 제목\n정상 문서".encode())
    index(client)
    found = docs(client, target["id"])
    assert found["깨짐.pdf"]["status"] == "error" and found["깨짐.pdf"]["error"]
    assert found["멀쩡.md"]["status"] == "ready"


def test_embedding_models_must_be_local(knowledge_app: tuple[Any, TestClient]) -> None:
    _, client = knowledge_app
    ollama = provider(client, "ollama", "qwen3")
    cloud_model = {"embedding_provider_id": ollama["id"], "embedding_model": "gpt-oss:120b-cloud"}
    refused = client.put(f"{API}/knowledge/settings", json=cloud_model)
    assert refused.status_code == 403 and refused.json()["code"] == "embed_cloud"
    remote = provider(client, "openai", "text-embedding-3-small", api_key="k")
    body = {"embedding_provider_id": remote["id"], "embedding_model": "text-embedding-3-small"}
    refused = client.put(f"{API}/knowledge/settings", json=body)
    assert refused.status_code == 403 and refused.json()["code"] == "embed_cloud"
    status = client.get(f"{API}/knowledge/settings").json()["status"]
    assert status["embedder"] == "off" and status["vector_backend"] in ("sqlite-vec", "python")


def test_private_space_documents_never_reach_cloud_or_mcp_callers(
    knowledge_app: tuple[Any, TestClient],
) -> None:
    app, client = knowledge_app
    use_embeddings(client)
    secret = space(client, "secret", private=True)
    public = space(client, "open")
    later = space(client, "later")
    upload(client, secret["id"], "비밀.md", "# 계획\n기밀 프로젝트 암호명 오로라".encode())
    upload(client, public["id"], "공개.md", "# 계획\n공개 프로젝트 이름 오로라".encode())
    upload(client, later["id"], "나중.md", "# 계획\n곧 비공개 프로젝트 오로라".encode())
    index(client)

    def titles(hits: list[dict[str, Any]]) -> set[str]:
        return {h["title"] for h in hits}

    mine = client.get(f"{API}/knowledge/search", params={"q": "프로젝트 오로라"}).json()
    assert titles(mine) == {"비밀.md", "공개.md", "나중.md"}  # the user sees everything
    error, hits = tool(client, "search_knowledge", {"query": "프로젝트 오로라"})
    assert not error and titles(hits) == {"공개.md", "나중.md"}
    error, text = tool(client, "search_knowledge", {"query": "오로라", "space_id": secret["id"]})
    assert error and "private" in text

    client.patch(f"{API}/spaces/{later['id']}", json={"private": True})
    _, hits = tool(client, "search_knowledge", {"query": "프로젝트 오로라"})
    assert titles(hits) == {"공개.md"}

    async def native(cloud: bool) -> set[str]:
        ctx = ToolContext(
            app.state.sessionmaker,
            app.state.hub,
            "agent:argos",
            public["id"],
            cloud=cloud,
            embed_query=app.state.knowledge.embed_query,
        )
        found = await search_knowledge(ctx, SearchKnowledgeArgs(query="프로젝트 오로라"))
        return {h["title"] for h in found}

    assert portal(client).call(native, True) == {"공개.md"}
    assert portal(client).call(native, False) == {"비밀.md", "공개.md", "나중.md"}
    embedder: FakeEmbedder = app.state.embedder_factory.embedder
    assert any("기밀 프로젝트" in t for call in embedder.calls for t in call)  # local only


def test_vector_search_works_without_sqlite_vec(
    knowledge_app: tuple[Any, TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the extension the same ranking comes from Python cosine distances."""
    _, client = knowledge_app
    use_embeddings(client)
    target = space(client, "vec")
    upload(client, target["id"], "a.md", "# 가\n해시 테이블 충돌 처리".encode())
    upload(client, target["id"], "b.md", "# 나\n이진 탐색 트리 회전".encode())
    index(client)
    params = {"q": "충돌 처리 해시"}
    with_vec = client.get(f"{API}/knowledge/search", params=params).json()
    monkeypatch.setattr(knowledge, "_vector_sql", False)
    without = client.get(f"{API}/knowledge/search", params=params).json()
    assert [h["chunk_id"] for h in with_vec] == [h["chunk_id"] for h in without]
    assert "semantic" in without[0]["matched"] and without[0]["title"] == "a.md"


def test_the_index_is_not_undone_from_the_ledger(knowledge_app: tuple[Any, TestClient]) -> None:
    """Documents are derived from files (a rescan restores them): their ledger entries
    are audit only. Unlinking a folder can be undone (the next scan re-indexes it)."""
    _, client = knowledge_app
    target = space(client, "ledger")
    upload(client, target["id"], "a.md", b"# a\nb")
    entries = client.get(f"{API}/events-log", params={"object_type": "knowledge_doc"}).json()
    refused = client.post(f"{API}/events-log/{entries[0]['id']}/undo")
    assert refused.status_code == 422 and refused.json()["code"] == "undo_unsupported"


# Review fixes: checks at the point of use -------------------------------------------------


def write_db(settings: Settings, sql: str, *params: Any) -> None:
    """A write from another connection (another task, the scanner) at a chosen moment."""
    with closing(sqlite3.connect(settings.db_path)) as db:
        db.execute(sql, params)
        db.commit()


def test_office_zip_bombs_are_refused_by_expanded_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(parsers, "MAX_PART_BYTES", 2000)
    monkeypatch.setattr(parsers, "MAX_TOTAL_BYTES", 3000)
    big = tmp_path / "big.docx"
    filler = "<w:p><w:r><w:t>" + "a" * 5000 + "</w:t></w:r></w:p>"
    with zipfile.ZipFile(big, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "word/document.xml", f'<w:document xmlns:w="{W}"><w:body>{filler}</w:body></w:document>'
        )
    assert big.stat().st_size < 1000  # small on disk, large inflated
    with pytest.raises(ParseError, match="size limit"):
        builtin_parse(big)
    deck = tmp_path / "many.pptx"  # each part under the cap, together over it
    text = "b" * 1500
    slide = f'<p:sld xmlns:p="urn:p" xmlns:a="{A}"><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:sld>'
    with zipfile.ZipFile(deck, "w", zipfile.ZIP_DEFLATED) as z:
        for n in (1, 2, 3):
            z.writestr(f"ppt/slides/slide{n}.xml", slide)
    with pytest.raises(ParseError, match="size limit"):
        builtin_parse(deck)
    assert builtin_parse(make_pptx(tmp_path / "ok.pptx")).page_count == 2  # normal files pass


def test_a_linked_folder_swapped_for_a_symlink_is_not_followed(
    knowledge_app: tuple[Any, TestClient], outside: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    _, client = knowledge_app
    notes = outside / "notes"
    notes.mkdir()
    (notes / "a.md").write_text("# a\npublic notes")
    elsewhere = tmp_path_factory.mktemp("elsewhere")  # outside the allowed roots
    (elsewhere / "a.md").write_text("# a\nsecret payroll")
    (elsewhere / "b.md").write_text("# b\nsecret salary")
    target = space(client, "swap")
    linked = client.post(f"{API}/spaces/{target['id']}/folders", json={"path": str(notes)})
    assert linked.status_code == 201
    index(client)
    assert sorted(docs(client, target["id"])) == ["a.md"]

    shutil.rmtree(notes)
    notes.symlink_to(elsewhere, target_is_directory=True)
    index(client, force=True)  # the scan refuses the folder; indexing re-checks too
    found = docs(client, target["id"])
    assert sorted(found) == ["a.md"] and found["a.md"]["status"] == "error"
    for q in ("payroll", "salary"):
        assert client.get(f"{API}/knowledge/search", params={"q": q}).json() == []


def test_cloud_search_rechecks_privacy_when_reading_citations(
    knowledge_app: tuple[Any, TestClient], settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, client = knowledge_app
    flip = space(client, "flip")
    upload(client, flip["id"], "a.md", b"# a\nquarterly roadmap draft")
    index(client)
    execute = AsyncSession.execute
    flipped: list[bool] = []

    async def made_private_meanwhile(self: Any, statement: Any, *args: Any, **kw: Any) -> Any:
        # Right before the search reads what it returns. In a thread: a blocked event loop
        # would keep a background writer from releasing the lock ("database is locked").
        columns: Any = getattr(statement, "column_descriptions", None)  # selects only
        if not flipped and columns and columns[0]["entity"] is KnowledgeChunk:
            flipped.append(True)
            sql = "UPDATE space SET private = 1 WHERE id = ?"
            await asyncio.to_thread(write_db, settings, sql, flip["id"])
        return await execute(self, statement, *args, **kw)

    monkeypatch.setattr(AsyncSession, "execute", made_private_meanwhile)
    error, hits = tool(client, "search_knowledge", {"query": "roadmap"})
    assert flipped and not error and hits == []


def test_a_stale_index_pass_does_not_overwrite_a_newer_version(
    knowledge_app: tuple[Any, TestClient], settings: Settings
) -> None:
    app, client = knowledge_app
    target = space(client, "race")
    upload(client, target["id"], "a.md", b"# a\nstale words")
    index(client)
    doc_id = docs(client, target["id"])["a.md"]["id"]
    real = settings.data_dir / "workspaces" / target["id"] / "uploads" / "a.md"
    raced: list[bool] = []

    class ChangedWhileParsing(FakeParser):
        def parse(self, path: Path) -> Parsed:
            parsed = super().parse(path)  # the old content
            if not raced:
                raced.append(True)
                real.write_text("# a\nfresh words")
                stat = real.stat()  # what the scanner records when it sees the change
                write_db(
                    settings,
                    "UPDATE knowledge_doc SET status = 'pending', size = ?, mtime = ? WHERE id = ?",
                    stat.st_size,
                    stat.st_mtime,
                    doc_id,
                )
            return parsed

    app.state.knowledge.parser = ChangedWhileParsing()
    index(client, force=True)
    assert raced and docs(client, target["id"])["a.md"]["status"] == "pending"
    index(client)  # the newer version
    assert docs(client, target["id"])["a.md"]["status"] == "ready"
    assert client.get(f"{API}/knowledge/search", params={"q": "fresh"}).json()
    assert not client.get(f"{API}/knowledge/search", params={"q": "stale"}).json()


def test_a_failed_upload_unlink_keeps_the_document(
    knowledge_app: tuple[Any, TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, client = knowledge_app
    target = space(client, "locked")
    doc = upload(client, target["id"], "keep.md", b"# k\nkept text").json()
    index(client)
    unlink = Path.unlink

    def locked(self: Path, missing_ok: bool = False) -> None:
        if self.name == "keep.md":
            raise PermissionError("in use")
        unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", locked)
    refused = client.delete(f"{API}/knowledge/docs/{doc['id']}")
    assert refused.status_code == 409 and refused.json()["code"] == "file_delete"
    index(client)
    assert [d["id"] for d in docs(client, target["id"]).values()] == [doc["id"]]
    monkeypatch.undo()
    assert client.delete(f"{API}/knowledge/docs/{doc['id']}").status_code == 204
    index(client)
    assert docs(client, target["id"]) == {}


# Review fixes, round 2 -------------------------------------------------------------------


def test_a_folder_swapped_after_the_checks_is_not_read(
    knowledge_app: tuple[Any, TestClient], outside: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """The parser reads a copy of the bytes opened link-free right after the checks: a
    swap between the checks and the parse cannot point it elsewhere."""
    app, client = knowledge_app
    notes = outside / "notes"
    notes.mkdir()
    (notes / "a.md").write_text("# a\npublic notes")
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    (elsewhere / "a.md").write_text("# a\nsecret payroll")
    target = space(client, "toctou")
    client.post(f"{API}/spaces/{target['id']}/folders", json={"path": str(notes)})
    swapped: list[bool] = []

    class SwapBeforeReading(FakeParser):
        def parse(self, path: Path) -> Parsed:
            if not swapped:  # after every check, before the parser opens anything
                swapped.append(True)
                shutil.rmtree(notes)
                notes.symlink_to(elsewhere, target_is_directory=True)
            return super().parse(path)

    app.state.knowledge.parser = SwapBeforeReading()
    index(client)
    assert swapped and docs(client, target["id"])["a.md"]["status"] == "ready"
    assert client.get(f"{API}/knowledge/search", params={"q": "public"}).json()
    assert client.get(f"{API}/knowledge/search", params={"q": "payroll"}).json() == []


def test_files_are_opened_without_following_links(tmp_path: Path) -> None:
    root = (tmp_path / "root").resolve()
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "ok.md").write_text("ok")
    secret = tmp_path / "secret.md"
    secret.write_text("secret")
    (root / "link.md").symlink_to(secret)
    (root / "linked").symlink_to(root / "sub", target_is_directory=True)
    os.mkfifo(root / "pipe.md")
    fd = knowledge._open_under(root, root / "sub" / "ok.md")  # pyright: ignore[reportPrivateUsage]
    with os.fdopen(fd, "rb") as handle:
        assert handle.read() == b"ok"
    for bad in ("link.md", "linked/ok.md", "pipe.md", "../secret.md", "missing.md"):
        with pytest.raises(ParseError):
            knowledge._open_under(root, root / bad)  # pyright: ignore[reportPrivateUsage]


# Review fixes, round 3 -------------------------------------------------------------------


def test_the_watcher_never_hashes_through_a_link(
    knowledge_app: tuple[Any, TestClient],
    outside: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A file swapped for a link after the folder was listed is not hashed through it:
    a link to an identical file elsewhere must not pass as "touched, unchanged"."""
    _, client = knowledge_app
    notes = outside / "notes"
    notes.mkdir()
    (notes / "a.md").write_text("# a\nsame words")
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    (elsewhere / "a.md").write_text("# a\nsame words")  # identical bytes, outside
    target = space(client, "hash")
    client.post(f"{API}/spaces/{target['id']}/folders", json={"path": str(notes)})
    index(client)
    os.utime(notes / "a.md", (1, 1))  # changed mtime: the scan hashes it
    listing = knowledge.list_files

    def swap_after_listing(root: Path, limit: int) -> dict[str, tuple[int, float]]:
        found = listing(root, limit)
        if (notes / "a.md").is_file() and not (notes / "a.md").is_symlink():
            (notes / "a.md").unlink()
            (notes / "a.md").symlink_to(elsewhere / "a.md")
        return found

    monkeypatch.setattr(knowledge, "list_files", swap_after_listing)
    index(client)
    found = docs(client, target["id"])["a.md"]
    assert found["status"] == "error" and "link" in found["error"]


def test_index_copies_are_owner_only_whatever_the_umask(
    settings: Settings, tmp_path_factory: pytest.TempPathFactory
) -> None:
    folder = tmp_path_factory.mktemp("private").resolve()
    source = folder / "diary.md"
    source.write_text("secret")
    source.chmod(0o600)
    settings.knowledge_roots = [folder]
    scratch = settings.data_dir / "tmp"
    scratch.mkdir(parents=True)
    scratch.chmod(0o755)  # left open by an earlier version
    before = os.umask(0o022)
    try:
        copy, _ = knowledge.snapshot_file(settings, "linked_folder", folder, source)
    finally:
        os.umask(before)
    assert scratch.stat().st_mode & 0o777 == 0o700
    assert copy.stat().st_mode & 0o777 == 0o600
    assert copy.read_text() == "secret"


# Review fixes, round 4 -------------------------------------------------------------------


def test_index_copies_refuse_a_linked_scratch_folder(
    settings: Settings, tmp_path_factory: pytest.TempPathFactory
) -> None:
    folder = tmp_path_factory.mktemp("notes").resolve()
    source = folder / "diary.md"
    source.write_text("secret")
    settings.knowledge_roots = [folder]
    outside = tmp_path_factory.mktemp("outside")
    outside.chmod(0o755)
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "tmp").symlink_to(outside, target_is_directory=True)
    with pytest.raises(knowledge.ParseError, match="not a plain folder"):
        knowledge.snapshot_file(settings, "linked_folder", folder, source)
    assert list(outside.iterdir()) == []
    assert outside.stat().st_mode & 0o777 == 0o755


def test_recovery_never_cleans_through_a_linked_scratch_folder(
    knowledge_app: tuple[Any, TestClient],
    settings: Settings,
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    app, client = knowledge_app
    scratch = settings.data_dir / "tmp"
    scratch.mkdir(exist_ok=True)
    (scratch / "index-left.md").write_text("a copy a stopped server left")
    client.portal.call(app.state.knowledge.recover)  # type: ignore[union-attr]
    assert list(scratch.iterdir()) == []  # its own leftovers go

    scratch.rmdir()
    outside = tmp_path_factory.mktemp("outside")
    (outside / "index-keep.txt").write_text("not ours")
    scratch.symlink_to(outside, target_is_directory=True)
    client.portal.call(app.state.knowledge.recover)  # type: ignore[union-attr]
    assert (outside / "index-keep.txt").read_text() == "not ours"


def test_two_letter_korean_words_are_searched(knowledge_app: tuple[Any, TestClient]) -> None:
    _, client = knowledge_app
    target = space(client, "os")["id"]
    upload(client, target, "a.md", "운영체제 개론".encode())
    upload(client, target, "b.md", "운영체제 과제 안내: 시험 전까지".encode())
    index(client)

    def found(query: str) -> list[str]:
        response = client.get(f"{API}/knowledge/search", params={"q": query, "space_id": target})
        return [c["rel_path"] for c in response.json()]

    assert found("과제 시험") == ["b.md"]
    assert found("과제 언제까지야") == ["b.md"]
    assert found("운영체제 과제") == ["b.md", "a.md"]  # both words rank above one


def test_documents_are_found_by_title_and_heading(
    knowledge_app: tuple[Any, TestClient], outside: Path
) -> None:
    _, client = knowledge_app
    target = space(client, "trip")["id"]
    decomposed = unicodedata.normalize("NFD", "여행 준비.md")  # as macOS may keep a name
    (outside / decomposed).write_text("여권과 충전기를 챙긴다")
    (outside / "Quarterly_Report.md").write_text("# 100% 예산\n숫자만 있다\n# 인원\n두 명")
    folder = client.post(f"{API}/spaces/{target}/folders", json={"path": str(outside)})
    assert folder.status_code == 201, folder.text
    index(client)

    def found(query: str) -> list[tuple[str, str | None]]:
        hits = client.get(f"{API}/knowledge/search", params={"q": query, "space_id": target})
        return [(unicodedata.normalize("NFC", h["title"]), h["section"]) for h in hits.json()]

    trip, report = "여행 준비.md", "Quarterly_Report.md"
    assert found("여행 준비") == [(trip, None)]  # two-letter words: LIKE
    assert found("quarterly report") == [(report, "100% 예산")]  # trigram
    assert found("예산") == [(report, "100% 예산")]
    assert found("인원") == [(report, "인원")]  # the chunk under that heading
    assert found("0%") == [(report, "100% 예산")]  # the short path; % is plain text
    assert found("행") == [(trip, None)]
    assert found("md") == [] and found("문서.md 없음") == []  # the file ending is no name
    assert found(" ") == []

    # Renamed: found by the new title only.
    (outside / decomposed).rename(outside / "제주 계획.md")
    index(client)
    assert found("여행 준비") == [] and found("제주 계획") == [("제주 계획.md", None)]


def test_a_title_does_not_push_out_better_text(knowledge_app: tuple[Any, TestClient]) -> None:
    _, client = knowledge_app
    target = space(client, "work")["id"]
    long = "\n".join(f"# {n}장\n관계없는 글 {n}" for n in range(60))
    for n in range(6):
        upload(client, target, f"회의 예산 {n}.md", long.encode())
    for n in range(5):
        upload(client, target, f"본문{n}.md", f"회의 예산은 {n}백만 원".encode())
    index(client)

    def titles(query: str, limit: int = 8) -> list[str]:
        params = {"q": query, "space_id": target, "limit": limit}
        return [h["title"] for h in client.get(f"{API}/knowledge/search", params=params).json()]

    hits = titles("회의 예산")
    bodies = {f"본문{n}.md" for n in range(5)}
    assert bodies < set(hits) and len(hits) == 8  # every text match, and one of three titles
    assert len(set(hits)) == 8  # one chunk of each document found by its title
    assert titles("회의 예산", 1)[0] in bodies
    # One word of four is not a title match.
    assert titles("회의 참석 명단 정리") and not [
        t for t in titles("회의 참석 명단 정리") if t not in bodies
    ]


def test_a_private_title_or_heading_never_reaches_a_cloud_caller(
    knowledge_app: tuple[Any, TestClient],
) -> None:
    _, client = knowledge_app
    secret = space(client, "secret", private=True)
    public = space(client, "open")
    upload(client, secret["id"], "오로라 계획.md", "# 암호 목록\n본문".encode())
    upload(client, public["id"], "오로라 공개.md", "# 암호 안내\n본문".encode())
    index(client)
    for query in ("오로라", "암호", "호"):  # trigram, LIKE and the short path
        mine = client.get(f"{API}/knowledge/search", params={"q": query}).json()
        assert {h["title"] for h in mine} == ({"오로라 계획.md", "오로라 공개.md"}), query
        failed, hits = tool(client, "search_knowledge", {"query": query})
        assert not failed and [h["title"] for h in hits] == ["오로라 공개.md"], query


def test_unlinking_a_folder_lets_other_writes_through(
    knowledge_app: tuple[Any, TestClient], outside: Path
) -> None:
    app, client = knowledge_app
    notes = outside / "many"
    notes.mkdir()
    for n in range(60):
        (notes / f"{n}.md").write_text(f"동적 계획법 {n}")
    target = space(client, "algo")["id"]
    source = client.post(f"{API}/spaces/{target}/folders", json={"path": str(notes)}).json()
    index(client)

    async def scenario() -> tuple[bool, int]:
        async def unlink() -> None:
            async with app.state.sessionmaker() as session:
                await knowledge.remove_source(session, app.state.hub, source["id"], "user")

        removing = asyncio.create_task(unlink())
        await asyncio.sleep(0.01)  # the removal holds the write lock first
        async with app.state.sessionmaker() as session:
            await services.create(
                session, app.state.hub, Task, {"space_id": target, "title": "t"}, "user"
            )
            during = await session.get(KnowledgeSource, source["id"]) is not None
        await removing
        async with app.state.sessionmaker() as session:
            left = await session.scalar(text("SELECT COUNT(*) FROM knowledge_fts"))
        return during, int(left or 0)

    during, left = client.portal.call(scenario)  # type: ignore[union-attr]
    assert during  # the task was saved while the folder was still being removed
    assert left == 0

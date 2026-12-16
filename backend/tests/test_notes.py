"""离线验证笔记从本机导入到带出处出题的完整流程。"""

from contextlib import closing
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import httpx
from fastapi.testclient import TestClient

from backend.app.db.notes import NoteStore
from backend.app.db.settings import SettingsStore
from backend.app.domain.models import PracticeError
from backend.app.domain.settings import PracticeSettings
from backend.app.integrations.bailian import BailianReviewer
from backend.app.integrations.embeddings import BailianEmbedder
from backend.app.main import create_app
from backend.app.services.notes import import_note, search_notes
from backend.app.services.practice import PracticeService
from backend.app.services.question_validation import validate_note_repairs
from backend.app.services.scheduler import PracticeScheduler
from backend.app.shared import create_shared_app
from backend.app.workflows.generation import build_generation_workflow

from .test_api import FakeModel


def _supported_evidence_report(context: dict) -> dict:
    return {"checks": [
        {"number": item["number"], "claims": [{"text": "模拟有依据的结论", "verdict": "supported", "evidence_ids": [1]}]}
        for item in context["questions"]
    ]}


def test_incomplete_note_explanation_uses_targeted_repair() -> None:
    with TemporaryDirectory() as temp:
        notes = NoteStore(Path(temp) / "notes.db")
        quote = "相同幂等键但载荷不同时拒绝请求。"
        import_note(notes, "幂等键.md", f"# 幂等键\n{quote}")
        source, = notes.excerpts()
        payload = json.loads(FakeModel().generate_candidate_batch("幂等键"))
        for item in payload["questions"]:
            item.update(source_ids=["S1"], source_evidence=[{"source_id": "S1", "quote": quote}])
        payload["questions"][1].update(
            prompt="单选：同一个幂等键的请求载荷变了，应怎么处理？ A. 返回旧结果 B. 拒绝请求",
            reference="最终答案：B\n解析：笔记明确指出",
        )
        payload["questions"][3]["reference"] = "必须使用分布式锁。"
        calls = []
        repaired_reference = f"最终答案：B\n解析：笔记明确指出{quote}"

        def verify(questions):
            calls.append(("verify", tuple(sorted(questions))))
            assert all(not q["reference"].endswith("笔记明确指出") for q in questions.values())
            return {number: ("笔记没有要求使用分布式锁",) for number, q in questions.items()
                    if "分布式锁" in q["reference"]}

        def repair(questions, issues, _sources):
            calls.append(("repair", tuple(sorted(questions))))
            assert "结尾不完整" in issues[2][0] and "分布式锁" in issues[4][0]
            assert questions[2]["preserve_completed_answer"] is True
            assert questions[4]["preserve_completed_answer"] is False
            return {number: {
                "reference": repaired_reference if number == 2 else quote,
                "source_ids": ["S1"], "source_evidence": [{"source_id": "S1", "quote": quote}], "reference_extension": "",
            } for number in questions}

        workflow = build_generation_workflow(lambda *_args, **_kwargs: json.dumps(payload),
                search_notes=lambda *_args: (source,), verify_sourced_answers=verify, repair_sourced_answers=repair)
        request = {"goal": "后端幂等键", "history_goal": "后端", "history_focus": "幂等键"}
        accepted = workflow.invoke(request)
        assert calls == [("verify", (1, 3, 4, 5)), ("repair", (2, 4)), ("verify", (2, 4))]
        assert len(accepted["questions"]) == 5
        assert accepted["questions"][1]["reference"].endswith(quote)
        assert accepted["questions"][1]["prompt"] == payload["questions"][1]["prompt"]
        assert accepted["questions"][2]["reference"] == payload["questions"][2]["reference"]

        for repaired_reference, expected_error in (
            ("最终答案：B\n解析：笔记明确指出", "结尾不完整"),
            (f"最终答案：B\n解析：{quote}首次成功时还要存储载荷指纹和结果。", "扩写了残缺解析"),
            (f"最终答案：A\n解析：{quote}", "改动了原有完整答案"),
        ):
            calls.clear()
            blocked = workflow.invoke(request)
            assert calls == [("verify", (1, 3, 4, 5)), ("repair", (2, 4))]
            assert "questions" not in blocked and blocked["error"]["stage"] == "repair_evidence"
            assert "第 2 题" in blocked["error"]["message"] and expected_error in blocked["error"]["message"]


def test_verify_each_sourced_answer_before_enqueuing() -> None:
    with TemporaryDirectory() as temp:
        notes = NoteStore(Path(temp) / "notes.db")
        quotes = (
            "相同幂等键和相同载荷的重试返回原结果。",
            "相同幂等键但载荷不同时拒绝请求。",
            "键的检查和存储必须与副作用原子执行。",
        )
        import_note(notes, "幂等键.md", "# 幂等键\n" + "\n".join(quotes))
        model = BailianReviewer(api_key="offline", model="qwen4-max")
        practice = PracticeService(model, notes=notes)
        payload = json.loads(FakeModel().generate_candidate_batch("幂等键"))
        for item in payload["questions"]:
            item.update({
                "source_ids": ["S1"],
                "source_evidence": [{"source_id": "S1", "quote": quote} for quote in quotes],
                "reference": "载荷相同时返回原结果，载荷不同时拒绝请求。",
                "reference_extension": "分布式锁是一种原文未说明的补充示例。",
            })

        scenario = "supported"
        calls = []
        repair_fields = ("reference", "source_ids", "source_evidence", "reference_extension")
        payload["questions"][2]["rubric"] = ["已保存的评分标准"]

        def respond(messages, name, schema, *, max_tokens):
            context = json.loads(messages[1]["content"])
            calls.append(name)
            if name == "question_batch":
                assert schema["properties"]["questions"]["items"]["properties"]["source_evidence"]["maxItems"] == 3
                return json.dumps(payload, ensure_ascii=False)
            if name == "repair_note_answers":
                failed, = context["questions"]
                assert failed["number"] == 3 and failed["repair_reasons"] == ["必须使用分布式锁"]
                assert all(quote in context["sources"][0]["text"] for quote in quotes)
                repair = {field: payload["questions"][2][field] for field in repair_fields}
                field_schema = schema["properties"]["repairs"]["properties"]["3"]["properties"]
                if failed["assessment_mode"] == "open":
                    assert "rubric" in field_schema and "rubric" in failed
                    repair["rubric"] = ["说明载荷相同时返回原结果"]
                else:
                    assert "rubric" not in field_schema and "rubric" not in failed
                if scenario == "extra_rubric":
                    repair["rubric"] = ["说明原子性得 3 分"]
                if scenario != "still_unsupported":
                    repair["reference"] = "同键同载荷返回原结果；不同载荷拒绝。"
                number = "4" if scenario == "wrong_number" else "3"
                return json.dumps({"repairs": {number: repair}}, ensure_ascii=False)
            assert name == "verify_note_answers" and max_tokens == 2400
            assert "分布式锁是一种原文未说明的补充示例" not in messages[1]["content"]
            question = context["questions"][0]
            assert question["evidence"] == [{"id": number, "quote": quote} for number, quote in enumerate(quotes, 1)]
            report = _supported_evidence_report(context)
            report["checks"][0]["claims"] = [
                {"text": "载荷相同返回原结果", "verdict": "supported", "evidence_ids": [1]},
                {"text": "载荷不同时拒绝请求", "verdict": "supported", "evidence_ids": [2]},
            ]
            if len(context["questions"]) == 1:
                assert question["number"] == 3
            for candidate, check in zip(context["questions"], report["checks"], strict=True):
                if "分布式锁" in candidate["reference"]:
                    check["claims"].append({"text": "必须使用分布式锁", "verdict": "unsupported", "evidence_ids": []})
            if scenario == "invalid":
                report["checks"][0]["claims"][0]["evidence_ids"] = [999]
            return json.dumps(report, ensure_ascii=False)

        state = {"goal": "后端幂等键", "history_goal": "后端", "history_focus": "幂等键"}
        with patch.object(model, "_chat_with_retry", side_effect=respond):
            accepted = practice._generation_workflow.invoke(state)
            assert calls == ["question_batch", "verify_note_answers"]
            assert len(accepted["questions"]) == 5 and len(accepted["questions"][0]["source_evidence"]) == 3
            payload["questions"][2]["reference"] += "必须使用分布式锁。"
            calls.clear()
            scenario = "repaired"
            repaired = practice._generation_workflow.invoke(state)
            assert calls == ["question_batch", "verify_note_answers", "repair_note_answers", "verify_note_answers"]
            assert repaired["questions"][2]["reference"] == "同键同载荷返回原结果；不同载荷拒绝。"
            assert repaired["questions"][2]["prompt"] == accepted["questions"][2]["prompt"]
            assert repaired["questions"][2]["rubric"] == ("已保存的评分标准",)
            assert repaired["questions"][:2] == accepted["questions"][:2]
            assert repaired["questions"][3:] == accepted["questions"][3:]
            for scenario, stage, detail, call_count in (
                ("still_unsupported", "verify_evidence", "第 3 题修复后仍缺少笔记依据", 4),
                ("invalid", "verify_evidence", "完整有效", 2),
                ("wrong_number", "repair_evidence", "题号或字段有误", 3),
                ("extra_rubric", "repair_evidence", "题号或字段有误", 3),
            ):
                calls.clear()
                blocked = practice._generation_workflow.invoke(state)
                assert blocked["error"]["stage"] == stage and detail in blocked["error"]["message"]
                assert "questions" not in blocked
                assert len(calls) == call_count

            patch_with_rubric = {field: payload["questions"][2][field] for field in (*repair_fields, "rubric")}
            try:
                validate_note_repairs(json.dumps(payload), accepted["citations"], {3: patch_with_rubric}, {3})
            except PracticeError as exc:
                assert "题号或字段有误" in str(exc)
            else:
                raise AssertionError("跳过模型客户端后，合并层也应拒绝客观题的 rubric 字段")

            calls.clear()
            scenario = "open_repair"
            payload["questions"][2]["assessment_mode"] = "open"
            repaired_open = practice._generation_workflow.invoke(state)
            assert repaired_open["questions"][2]["rubric"] == ("说明载荷相同时返回原结果",)
            assert calls == ["question_batch", "verify_note_answers", "repair_note_answers", "verify_note_answers"]
            calls.clear()
            evidence = payload["questions"][0]["source_evidence"]
            evidence.append(evidence[0])
            blocked = practice._generation_workflow.invoke(state)
            assert calls == ["question_batch"] and blocked["error"]["stage"] == "validate"


def test_word_and_pdf_import_retrieval() -> None:
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    word = BytesIO()
    with ZipFile(word, "w") as archive:
        archive.writestr("word/document.xml", """
            <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
            <w:body>
                <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>分布式系统</w:t></w:r></w:p>
                <w:p><w:pPr><w:pStyle w:val="CustomSection"/></w:pPr><w:r><w:t>时钟</w:t></w:r></w:p>
                <w:p><w:r><w:t>vectorclock 可以表示事件的因果关系。</w:t></w:r></w:p>
            </w:body></w:document>""")
        archive.writestr("word/styles.xml", """
            <w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
                <w:style w:styleId="CustomSection"><w:pPr><w:outlineLvl w:val="1"/></w:pPr></w:style>
            </w:styles>""")

    def pdf(*pages: str) -> bytes:
        writer = PdfWriter()
        for text in pages:
            page = writer.add_blank_page(width=300, height=300)
            if text:
                n = NameObject
                page[n("/Resources")] = DictionaryObject({n("/Font"): DictionaryObject({n("/F1"): DictionaryObject({
                    n("/Type"): n("/Font"), n("/Subtype"): n("/Type1"), n("/BaseFont"): n("/Helvetica"),
                })})})
                stream = DecodedStreamObject()
                stream.set_data(f"BT /F1 12 Tf 20 220 Td ({text}) Tj ET".encode("ascii"))
                page[n("/Contents")] = stream
        target = BytesIO()
        writer.write(target)
        return target.getvalue()

    with TemporaryDirectory() as temp:
        folder = Path(temp)
        notes = NoteStore(folder / "notes.db")
        original, _ = import_note(notes, "旧笔记.md", "# 原始章节\n继续保留的文字。")
        with closing(sqlite3.connect(notes.database)) as connection, connection:
            connection.execute("ALTER TABLE note_excerpts DROP COLUMN page")
        notes = NoteStore(notes.database)
        assert notes.excerpts(original.id)[0].citation == "旧笔记.md › 原始章节（第 2 行）"
        model = BailianReviewer(api_key="offline")
        practice = PracticeService(model, notes=notes)
        scheduler = PracticeScheduler(SettingsStore(folder / "settings.db"), practice.generate_for_settings)
        app = create_app(model, scheduler=scheduler, web_root=folder, request_exit=lambda: None, notes=notes)
        documents = "/v1/settings/notes/documents"
        body = pdf("", "Lamport clocks provide a logical ordering.")
        with TestClient(app, base_url="http://127.0.0.1:8765") as browser:
            assert browser.post(documents, params={"name": "clocks.pdf"}, content=body).status_code == 403
            browser.get("/v1/settings").raise_for_status()
            for name, content in (("系统.docx", word.getvalue()), ("clocks.pdf", body)):
                response = browser.post(documents, params={"name": name}, content=content).raise_for_status()
                assert response.json()["chunks"] == 1
                assert browser.post(documents, params={"name": name}, content=content).json() == response.json()
            scanned = browser.post(documents, params={"name": "clocks.pdf"}, content=pdf(""))
            assert scanned.status_code == 422 and "OCR" in scanned.json()["detail"]
            assert browser.post(documents, params={"name": "bad.docx"}, content=b"bad").status_code == 422
            assert browser.post(documents, params={"name": "bad.jpg"}, content=b"img").status_code == 422
            assert browser.post(documents, params={"name": "../bad.pdf"}, content=body).status_code == 422
            with patch("backend.app.api.notes.MAX_DOCUMENT_BYTES", 32):
                assert browser.post(documents, params={"name": "big.pdf"}, content=body).status_code == 413
            assert len(browser.get("/v1/settings/notes").json()) == 3

        reopened = NoteStore(notes.database)
        word_hit, = search_notes(reopened, "分布式系统", "vectorclock")
        pdf_hit, = search_notes(reopened, "分布式系统", "lamport")
        assert word_hit.citation == "系统.docx › 分布式系统 › 时钟"
        assert pdf_hit.citation == "clocks.pdf（第 2 页）"

        def emit(messages, name, _schema, *, max_tokens):
            context = json.loads(messages[1]["content"])
            if name == "verify_note_answers":
                return json.dumps(_supported_evidence_report(context))
            assert "Lamport" in context["笔记片段"][0]["正文"]
            draft = json.loads(FakeModel().generate_candidate_batch("分布式系统"))
            for item in draft["questions"]:
                item["source_ids"] = ["S1"]
                item["source_evidence"] = [{"source_id": "S1", "quote": "Lamport clocks provide a logical ordering."}]
            return json.dumps(draft)

        with patch.object(model, "_chat_with_retry", side_effect=emit):
            questions = practice.generate_for_settings(PracticeSettings(goal="分布式系统", focus="lamport"))
            assert all(question.sources == (pdf_hit.citation,) for question in questions)

        shared = create_shared_app(folder / "shared", model_factory=FakeModel)
        with TestClient(shared) as alice, TestClient(shared) as bob:
            for browser, username in ((alice, "alice"), (bob, "bob")):
                browser.post("/v1/auth/register", json={
                    "username": username, "password": "offline-password-123",
                }).raise_for_status()
            shared_note = alice.post(documents, params={"name": "shared.pdf"}, content=body).raise_for_status().json()
            assert alice.get("/v1/settings/notes").json() == [shared_note]
            assert bob.get("/v1/settings/notes").json() == []
            assert bob.delete(f"/v1/settings/notes/{shared_note['id']}").status_code == 404


def test_notes_rank_body_ahead_of_attribution() -> None:
    sample = Path(__file__).resolve().parents[2] / "sample-notes" / "速度与加速度.md"
    with TemporaryDirectory() as temp:
        notes = NoteStore(Path(temp) / "notes.db")
        summary, created = import_note(notes, sample.name, sample.read_text(encoding="utf-8"))
        assert created and summary.chunks == 7
        hits = search_notes(notes, "高中物理", "速度与加速度")
        assert len(hits) == 4
        assert all(not excerpt.text.startswith("资料来源") for excerpt in hits)
        assert any(excerpt.first_line == 7 and "平均速度" in excerpt.heading for excerpt in hits)
        assert any(excerpt.first_line == 19 and "瞬时加速度" in excerpt.text for excerpt in hits)
        assert search_notes(notes, "英语", "雅思写作") == ()

        import_note(notes, "速度与加速度补充.md",
                    "# 速度与加速度\n\n## 热学\n热传导与温差有关。\n\n## 力学\n瞬时加速度等于速度变化率。")
        hits = search_notes(notes, "高中物理", "速度与加速度")
        assert all("热学" not in excerpt.heading for excerpt in hits)

        import_note(notes, "文言练习.txt",
                    "常见实词：走，跑。\n\n虚词示例：而，可以用于连接分句。\n\n例题翻译：见下面示例。")
        hits = search_notes(notes, "根据导入的语文笔记出题", "文言文实词虚词释义与句子翻译")
        assert len(hits) == 3 and all(excerpt.name == "文言练习.txt" for excerpt in hits)


def test_optional_hybrid_notes_caches_vectors_and_falls_back() -> None:
    with TemporaryDirectory() as temp:
        database = Path(temp) / "notes.db"
        notes = NoteStore(database)
        mechanics, _ = import_note(notes, "物理.md", "# 平均速度\n位移除以经过的时间。")
        sqlite, _ = import_note(notes, "SQLite.md", "# 事务原子性\n成对更新，任意一步失败即回滚。")
        embedder = BailianEmbedder("offline", "https://example.test/v1")
        model = BailianReviewer(api_key="offline", model="qwen4-max")
        settings = PracticeSettings(goal="数据库", focus="两笔改动都撤回")
        requests = []
        rejected = False

        def transport(_client, request, **_kwargs):
            assert str(request.url) == "https://example.test/v1/embeddings"
            payload = json.loads(request.content)
            assert payload["model"] == "text-embedding-v4" and payload["dimensions"] == 1024
            requests.append(payload["input"])
            if rejected:
                return httpx.Response(503, json={"error": "temporary outage"}, request=request)
            vectors = [
                {"index": index, "embedding": ([1, 0] if "平均速度" in text else [0, 1]) + [0] * 1022}
                for index, text in enumerate(payload["input"])
            ]
            return httpx.Response(200, json={"data": list(reversed(vectors))}, request=request)

        def emit(messages, name, _schema, *, max_tokens):
            context = json.loads(messages[1]["content"])
            if name == "verify_note_answers":
                return json.dumps(_supported_evidence_report(context))
            payload = json.loads(FakeModel().generate_candidate_batch(context["学习目标"]))
            if context.get("笔记片段"):
                assert len(context["笔记片段"]) == 1
                for question in payload["questions"]:
                    question["source_ids"] = ["S1"]
                    question["source_evidence"] = [{"source_id": "S1", "quote": context["笔记片段"][0]["正文"]}]
            return json.dumps(payload)

        with patch.object(httpx.Client, "send", autospec=True, side_effect=transport), patch.object(
            model, "_chat_with_retry", side_effect=emit,
        ):
            practice = PracticeService(model, notes=notes, embedder=embedder)
            assert all(not item.sources for item in practice.generate_for_settings(settings))
            assert not requests
            opted_in = replace(settings, hybrid_retrieval=True)
            batch = practice.generate_for_settings(opted_in)
            assert all(item.sources[0].startswith("SQLite.md") for item in batch)
            assert len(requests) == 1 and len(requests[0]) == 3
            reopened = NoteStore(database)
            assert len(reopened.embeddings(embedder.cache_key)) == 2
            restored = PracticeService(model, notes=reopened, embedder=embedder)
            assert restored.generate_for_settings(opted_in) == batch
            assert requests[-1] == [settings.focus]

            rejected = True
            fallback = PracticeSettings(goal="物理", focus="平均速度", hybrid_retrieval=True)
            assert all(item.sources[0].startswith("物理.md") for item in restored.generate_for_settings(fallback))
            assert requests[-1] == ["平均速度"]
            assert reopened.delete(sqlite.id)
            assert list(reopened.embeddings(embedder.cache_key)) == [f"{mechanics.id}:1"]


def test_notes_import_retrieval_and_citations() -> None:
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        notes = NoteStore(folder / "notes.db")
        model = BailianReviewer(api_key="offline", model="qwen4-max", base_url="https://example.test/v1")
        practice = PracticeService(model, notes=notes)
        scheduler = PracticeScheduler(SettingsStore(folder / "settings.db"), practice.generate_for_settings)
        with patch.object(scheduler, "refresh_questions", wraps=scheduler.refresh_questions) as refresh:
            app = create_app(model, scheduler=scheduler, web_root=folder, request_exit=lambda: None, notes=notes)
        path = "/v1/settings/notes"
        with TestClient(app, base_url="http://127.0.0.1:8765") as browser:
            upload = {"name": "高中物理.md", "text":
                      "# 运动学\n\n## 速度与加速度\n加速度表示速度对时间的变化率。\n\n"
                      "## 热学\n热量传递与温差有关。\n"}
            assert browser.post(path, json=upload).status_code == 403
            browser.get("/v1/settings").raise_for_status()
            assert browser.post(path, json=upload, headers={"Origin": "https://example.test"}).status_code == 403
            assert browser.post(path, json={**upload, "name": "../其他.md"}).status_code == 422
            assert browser.post(path, json={**upload, "name": "其他.pdf"}).status_code == 422
            note = browser.post(path, json=upload).raise_for_status().json()
            assert note["chunks"] == 2
            assert browser.post(path, json=upload).raise_for_status().json() == note
            assert refresh.call_count == 1
            browser.post(path, json={"name": "词汇.txt", "text": "abandon 表示放弃。"}).raise_for_status()
            assert refresh.call_count == 2
            assert len(NoteStore(folder / "notes.db").list()) == 2
            browser.post(path, json={"name": "Backend.md", "text": "# C#\nDjango 属于 Python 生态。"}).raise_for_status()
            assert search_notes(notes, "编程", "Go") == ()
            csharp, = search_notes(notes, "编程", "C#")
            assert csharp.citation == "Backend.md › C#（第 2 行）"

            physics = PracticeSettings("物理", 5, 15, False, "速度与加速度")
            matched, = search_notes(notes, physics.goal, physics.focus)
            assert matched.citation == "高中物理.md › 运动学 › 速度与加速度（第 4 行）"
            assert matched.text == "加速度表示速度对时间的变化率。"
            pending_citation = "S1"

            def simulate(messages, name, schema, *, max_tokens):
                context = json.loads(messages[1]["content"])
                if name == "verify_note_answers":
                    return json.dumps(_supported_evidence_report(context))
                generated = json.loads(FakeModel().generate_candidate_batch(context["学习目标"]))
                fields = schema["properties"]["questions"]["items"]["properties"]
                if "笔记片段" in context:
                    assert context["笔记片段"] == [
                        {"id": "S1", "章节": "运动学 › 速度与加速度", "正文": matched.text},
                    ]
                    assert fields["source_ids"]["items"]["enum"] == ["S1"]
                    assert "高中物理.md" not in messages[1]["content"]
                    for item in generated["questions"]:
                        item["reference"] = "加速度是速度对时间的变化率。"
                        item["source_ids"] = [pending_citation]
                        item["source_evidence"] = [{"source_id": pending_citation, "quote": matched.text}]
                        item["reference_extension"] = "可以另找不同时间间隔的速度变化来练习。"
                else:
                    assert "source_ids" not in fields
                return json.dumps(generated)

            with patch.object(model, "_chat_with_retry", side_effect=simulate):
                batch = practice.generate_for_settings(physics)
                assert len(batch) == 5 and all(question.sources == (matched.citation,) for question in batch)
                assert all("变化率" in question.reference for question in batch)
                assert all(question.source_evidence == ((matched.citation, matched.text),) for question in batch)
                assert all(question.reference_extension and question.reference_extension not in question.reference
                           for question in batch)
                unrelated = practice.generate_for_settings(PracticeSettings("英语", 5, 15, False, "雅思阅读"))
                assert len(unrelated) == 5 and all(not question.sources for question in unrelated)
                pending_citation = "S99"
                try:
                    practice.generate_for_settings(physics)
                except PracticeError as exc:
                    assert "缺少有效的笔记出处" in str(exc)
                else:
                    raise AssertionError("未提供的出处不能进入题库")
                browser.delete(f"{path}/{note['id']}").raise_for_status()
                assert refresh.call_count == 4
                assert search_notes(notes, physics.goal, physics.focus) == ()
                assert all(not question.sources for question in practice.generate_for_settings(physics))

"""Builder + walker tests: per-table section SQL is deterministic and executes.

Each table owns one reviewable file (``sql/<block>/<table>.sql``) containing
``-- === <section> ===`` delimited sections.  These tests generate a fresh tree,
verify it matches the registry, and run it through ``ReportWalk`` against an
in-memory SQLite mirror — including deliberately broken rows (orphans) that a
triage agent must be able to see, not a consistent database.
"""

from __future__ import annotations

from learning_platform.agentic_ops.contracts.mcp import ReportScope
from learning_platform.agentic_ops.reporting.blocks import build_default_world
from learning_platform.agentic_ops.reporting.core.rp_bootstrap import (
    verify_blocks,
    world_fingerprint,
)
from learning_platform.agentic_ops.reporting.core.rp_loader import SqlLoader
from learning_platform.agentic_ops.reporting.core.rp_scope import ScopeResolver
from learning_platform.agentic_ops.reporting.core.rp_sql_builder import (
    DownSource,
    EmptySource,
    SeedSource,
    UpSource,
    adapt_parent_keys,
    build_key_plan,
    generate_all,
    generate_table_sql,
    parse_sections,
    table_file_path,
)
from learning_platform.agentic_ops.reporting.core.rp_walker import ReportWalk
from learning_platform.agentic_ops.reporting.rp_models import TableSpec, value_link
from tests.unit._report_helpers import seed_lp_doc_chain


def _walk(world, loader, session, scope_kind, params):
    return ReportWalk(
        world=world,
        loader=loader,
        session=session,
        scope_kind=scope_kind,
        params=params,
    )


def test_generation_is_deterministic_and_one_file_per_table(tmp_path) -> None:
    world = build_default_world()
    files_a = generate_all(world, tmp_path / "a")
    files_b = generate_all(world, tmp_path / "b")
    assert len(files_a) == len(world.tables) == 37
    texts_a = {p.relative_to(tmp_path / "a").as_posix(): p.read_text() for p in files_a}
    texts_b = {p.relative_to(tmp_path / "b").as_posix(): p.read_text() for p in files_b}
    assert texts_a == texts_b


def test_generated_tree_verifies_against_registry(tmp_path) -> None:
    world = build_default_world()
    generate_all(world, tmp_path)
    verify_blocks(world, tmp_path)
    for block_name, block in world.blocks.items():
        for table_name in block.table_names:
            path = table_file_path(
                world=world,
                block_name=block_name,
                table_name=table_name,
                sql_root=tmp_path,
            )
            assert path.exists()


def test_parse_sections_roundtrip(tmp_path) -> None:
    world = build_default_world()
    generate_all(world, tmp_path)
    text = (tmp_path / "pipeline" / "lp_documents.sql").read_text(encoding="utf-8")
    sections = parse_sections(text)
    assert "global_count" in sections
    assert "global_rows" in sections
    assert "gaps" in sections
    assert "scoped_count:document" in sections
    assert "scoped_seed:document" in sections
    assert sections["global_count"].startswith("SELECT COUNT(*)")


def test_key_plan_document_scope() -> None:
    world = build_default_world()
    plan = build_key_plan(world, "document")
    assert isinstance(plan["lp_documents"], SeedSource)
    assert isinstance(plan["lp_document_process"], UpSource)
    assert isinstance(plan["lp_book_process"], DownSource)
    assert isinstance(plan["lp_book_lesson"], DownSource)
    assert isinstance(plan["lp_agent_flashcards"], DownSource)
    assert isinstance(plan["lp_book_process"].parent_table, str)  # type: ignore[attr-defined]


def test_key_plan_course_scope() -> None:
    world = build_default_world()
    plan = build_key_plan(world, "course")
    assert isinstance(plan["courses"], SeedSource)
    assert isinstance(plan["documents"], UpSource)
    assert isinstance(plan["units"], DownSource)
    # pipeline has no course anchor: everything out of scope
    assert isinstance(plan["lp_documents"], EmptySource)


def test_key_plan_global_scope_returns_empty() -> None:
    world = build_default_world()
    assert build_key_plan(world, "global") == {}


def test_junction_table_uses_fk_column_not_nonexistent_id() -> None:
    """course_documents has a composite PK — scoped SQL must use its FK column."""
    world = build_default_world()
    sql = generate_table_sql(
        world=world, block_name="course_legacy", table_name="course_documents"
    )
    sections = parse_sections(sql)
    assert '"course_documents"."id"' not in sql
    assert '"course_documents"."course_id"' in sections["scoped_keys:course"]
    assert '"course_documents"."document_id"' in sections["scoped_keys:document"]
    assert '"course_documents"."course_id" IN (:table_keys)' in sections["scoped_count:course"]
    assert '"course_documents"."document_id" IN (:table_keys)' in sections["scoped_count:document"]


def test_junction_table_up_hops_use_child_fk_column() -> None:
    """documents (course scope) and courses (document scope) hop through the
    course_documents FK column, never its (non-existent) id."""
    world = build_default_world()
    documents = generate_table_sql(world=world, block_name="course_legacy", table_name="documents")
    assert (
        '"course_documents"."course_id" IN (:child_keys)'
        in parse_sections(documents)["scoped_keys:course"]
    )
    courses = generate_table_sql(world=world, block_name="course_legacy", table_name="courses")
    assert (
        '"course_documents"."document_id" IN (:child_keys)'
        in parse_sections(courses)["scoped_keys:document"]
    )


async def test_scoped_count_executes_doc_scope(report_session_factory, report_sql_root) -> None:
    world = build_default_world()
    generate_all(world, report_sql_root)
    loader = SqlLoader(report_sql_root)

    async with report_session_factory() as session:
        seeded = await seed_lp_doc_chain(session)
        params = await ScopeResolver().resolve(
            session=session,
            scope=ReportScope(kind="document", document_id=str(seeded["document"].id)),
        )
        walk = _walk(world, loader, session, "document", params)
        assert await walk.row_count("lp_agent_flashcards") == 1
        assert await walk.row_count("lp_document_process") == 1


async def test_orphan_count_reports_broken_weak_fk(
    report_session_factory, report_sql_root
) -> None:
    world = build_default_world()
    generate_all(world, report_sql_root)
    loader = SqlLoader(report_sql_root)

    async with report_session_factory() as session:
        await seed_lp_doc_chain(session)
        walk = _walk(world, loader, session, "global", {})
        gaps = await walk.gaps("lp_book_process")
    broken = [g for g in gaps if g.orphan_count > 0]
    assert len(broken) == 1
    assert broken[0].child_table == "lp_book_process"
    assert broken[0].parent_table == "lp_documents"


async def test_rows_exclude_binary_and_json_columns(
    report_session_factory, report_sql_root
) -> None:
    world = build_default_world()
    generate_all(world, report_sql_root)
    loader = SqlLoader(report_sql_root)

    rows_sql = generate_table_sql(
        world=world, block_name="pipeline", table_name="lp_document_images"
    )
    assert "image_data" not in rows_sql

    documents_sql = generate_table_sql(
        world=world, block_name="pipeline", table_name="lp_documents"
    )
    assert "metadata" not in documents_sql
    assert "nodes" not in documents_sql

    async with report_session_factory() as session:
        await seed_lp_doc_chain(session)
        walk = _walk(world, loader, session, "global", {})
        rows = await walk.rows("lp_document_images", limit=25, offset=0)
    assert len(rows) == 1
    assert "image_data" not in rows[0].row_data
    assert rows[0].row_data["document_id"]


async def test_null_stats_report_empty_and_null(report_session_factory, report_sql_root) -> None:
    world = build_default_world()
    generate_all(world, report_sql_root)
    loader = SqlLoader(report_sql_root)

    async with report_session_factory() as session:
        await seed_lp_doc_chain(session)
        walk = _walk(world, loader, session, "global", {})
        stats = await walk.null_stats("lp_book_lesson")
    title = next(s for s in stats if s.column_name == "title")
    assert title.null_count == 0
    assert title.empty_string_count == 0  # 'Lesson 1' is populated


def test_legacy_table_rows_use_unquoted_star() -> None:
    """Tables without ORM metadata fall back to `"table".*` (star unquoted)."""
    world = build_default_world()
    sql = generate_table_sql(
        world=world, block_name="course_legacy", table_name="course_documents"
    )
    sections = parse_sections(sql)
    assert '"course_documents".*' in sections["global_rows"]
    assert '"course_documents"."*"' not in sections["global_rows"]


def test_world_fingerprint_is_stable_and_version_sensitive() -> None:
    world = build_default_world()
    assert world_fingerprint(world) == world_fingerprint(build_default_world())

    mutated = build_default_world()
    mutated.tables["extra_table"] = TableSpec(name="extra_table")
    mutated.blocks["pipeline"].table_names.append("extra_table")
    assert world_fingerprint(mutated) != world_fingerprint(world)

    moved = build_default_world()
    moved.blocks["book"].table_names.remove("lp_book_item")
    moved.blocks["pipeline"].table_names.append("lp_book_item")
    assert world_fingerprint(moved) != world_fingerprint(world)


def test_world_fingerprint_rejects_block_missing_anchor() -> None:
    world = build_default_world()
    world.blocks["pipeline"].anchors.pop("course")
    assert world_fingerprint(world) != world_fingerprint(build_default_world())


def test_service_regenerates_stale_sql_tree(report_session_factory, report_sql_root) -> None:
    from learning_platform.agentic_ops.reporting.service import TriageReportService

    service = TriageReportService(
        session_factory=report_session_factory,
        sql_root=report_sql_root,
    )
    marker = report_sql_root / "_generated.txt"
    assert marker.exists()

    target = report_sql_root / "book" / "lp_book_lesson.sql"
    original = target.read_text(encoding="utf-8")
    target.write_text("SELECT broken", encoding="utf-8")

    marker.write_text("generated", encoding="utf-8")
    service.ensure_blocks_ready()

    assert target.read_text(encoding="utf-8") == original
    assert marker.read_text(encoding="utf-8").strip() == world_fingerprint(service._world)


def test_adapt_parent_keys_dashes_postgres_uuid_objects() -> None:
    """asyncpg returns UUID objects for a uuid parent column; a varchar child
    column needs dashed strings, so key adaptation must stringify them
    (regression: DataError 'expected str, got UUID')."""
    import uuid

    link = value_link(
        "lp_book_process.document_id->lp_documents.id",
        "lp_book_process",
        "lp_documents",
        "document_id",
        child_cast="text",
        parent_cast="text",
    )
    keys = [uuid.UUID("13154790-b222-11f7-d68a-fd61aec6885f")]
    assert adapt_parent_keys(keys, link) == ["13154790-b222-11f7-d68a-fd61aec6885f"]


def test_adapt_parent_keys_dashes_dashless_hex_strings() -> None:
    import uuid

    link = value_link(
        "lp_book_process.document_id->lp_documents.id",
        "lp_book_process",
        "lp_documents",
        "document_id",
        child_cast="text",
        parent_cast="text",
    )
    keys = [uuid.UUID("13154790-b222-11f7-d68a-fd61aec6885f").hex]
    assert adapt_parent_keys(keys, link) == ["13154790-b222-11f7-d68a-fd61aec6885f"]


def test_adapt_parent_keys_leaves_native_type_links_untouched() -> None:
    """Links without a text cast compare uuid-to-uuid: keys stay UUID objects."""
    import uuid

    link = value_link(
        "lp_document_images.document_id->lp_documents.id",
        "lp_document_images",
        "lp_documents",
        "document_id",
    )
    key = uuid.UUID("13154790-b222-11f7-d68a-fd61aec6885f")
    assert adapt_parent_keys([key], link) == [key]

"""Bridge tree -> canonical DocumentNode mapper for parser2."""

from __future__ import annotations

import logging
from uuid import uuid4

from learning_platform.models.document import (
    BlockStyle,
    BoundingBox,
    CodeBlock,
    DocumentNode,
    Equation,
    Figure,
    FontInfo,
    FormAreaBlock,
    Heading,
    HeadingLevel,
    InlineStyle,
    Link,
    ListBlock,
    ListItem,
    ListStyle,
    PageFooter,
    PageHeader,
    Paragraph,
    SourceLocation,
    StyledText,
    TableBlock,
    TableCell,
    TableRow,
    TextItem,
    TextRun,
)
from learning_platform.stages.parser2.docling_pymupdf_merger import BridgeDocument, BridgeNode

_LOG = logging.getLogger(__name__)


def build_document_tree(bridge: BridgeDocument, source: str) -> DocumentNode:
    """Build canonical document tree from bridge tree."""
    root = _map_bridge_node(bridge.root, source)
    id_map: dict[str, DocumentNode] = {bridge.root.id: root}
    _build_children(bridge.root, root, source, id_map)
    _assign_global_dfs_sequence(root)
    _hydrate_list_groups(root)
    return root


def _build_children(
    bridge_parent: BridgeNode,
    parent_node: DocumentNode,
    source: str,
    id_map: dict[str, DocumentNode],
) -> None:
    for child in bridge_parent.children:
        if (
            isinstance(parent_node.content, TableBlock)
            and child.metadata.get("role") == "AI-table_row"
        ):
            # Rows/cells are folded into TableBlock.rows by _build_table_block.
            continue
        mapped_child = _map_bridge_node(child, source)
        mapped_child.parent_id = parent_node.id
        parent_node.children.append(mapped_child)
        id_map[child.id] = mapped_child
        _build_children(child, mapped_child, source, id_map)


def _map_bridge_node(node: BridgeNode, source: str) -> DocumentNode:
    role = str(node.metadata.get("role", ""))

    if role == "AI-table_row":
        mapped = DocumentNode(
            id=uuid4(),
            content=Paragraph(text=StyledText(runs=[TextRun(text="")])),
            metadata={
                "role": "AI-table_row",
                "table_row_index": node.metadata.get("table_row_index", 0),
            },
        )
    elif role == "page_header":
        mapped = DocumentNode(
            id=uuid4(),
            content=PageHeader(
                text=StyledText(runs=[TextRun(text=node.text, style=_inline_style(node))])
            ),
        )
    elif role == "page_footer":
        mapped = DocumentNode(
            id=uuid4(),
            content=PageFooter(
                text=StyledText(runs=[TextRun(text=node.text, style=_inline_style(node))]),
                page_number=node.page_no,
            ),
        )
    elif role in {"pdf_outline_link", "pdf_link"}:
        link_type = node.metadata.get("link_type", "external")
        mapped = DocumentNode(
            id=uuid4(),
            content=Link(
                link_type=link_type,
                text=StyledText(runs=[TextRun(text=node.text, style=_inline_style(node))]),
                url=node.metadata.get("uri", ""),
                page_number=node.metadata.get("target_page", 0),
                outline_level=node.metadata.get("outline_level", 0),
            ),
        )
    elif role == "AI-table_cell":
        mapped = _make_text_node(node)
        mapped.metadata["role"] = "AI-table_cell"
        mapped.metadata["table_row_index"] = node.metadata.get("table_row_index", 0)
        mapped.metadata["table_col_index"] = node.metadata.get("table_col_index", 0)
        mapped.metadata["row_span"] = node.metadata.get("row_span", 1)
        mapped.metadata["col_span"] = node.metadata.get("col_span", 1)
        mapped.metadata["is_header"] = bool(node.metadata.get("is_header", False))
    elif node.label in {"AI-BODY"}:
        mapped = DocumentNode(
            id=uuid4(),
            content=Paragraph(text=StyledText(runs=[TextRun(text="")])),
            metadata={"role": "document_root", "label": "AI-BODY"},
        )
    elif node.is_synthetic and node.label.lower() in {"picture", "figure", "image"}:
        # Synthetic picture nodes carry real image data (e.g. fitz fallback),
        # so they must map to a Figure, not an empty container.
        mapped = _map_content_node(node)
    elif node.is_synthetic:
        mapped = DocumentNode(
            id=uuid4(),
            content=Paragraph(text=StyledText(runs=[TextRun(text="")])),
            metadata={
                "role": "AI-synthetic_container",
                "label": node.label or "AI-CONTAINER",
            },
        )
    else:
        mapped = _map_content_node(node)

    _apply_common_attributes(mapped, node, source)
    return mapped


def _map_content_node(node: BridgeNode) -> DocumentNode:
    lowered = node.label.lower()
    name = node.name

    if lowered == "page_header":
        return _make_text_node(node, role="page_header")
    if lowered == "page_footer":
        return _make_text_node(node, role="page_footer")

    if name == "TitleItem" or lowered == "title":
        return _make_heading_node(node, HeadingLevel.CHAPTER)
    if name == "SectionHeaderItem" or lowered in {"section_header", "subtitle"}:
        level = _map_heading_level(int(node.level or 1))
        return _make_heading_node(node, level)
    if lowered == "form_area":
        return DocumentNode(id=uuid4(), content=FormAreaBlock())
    if name == "ListItem" or lowered in {"list_item", "checkbox_item"}:
        return _make_list_item_node(node)
    if lowered == "list":
        return _make_list_group_node(node)
    if name == "TableItem" or lowered == "table":
        return DocumentNode(
            id=uuid4(),
            content=_build_table_block(node),
        )
    if name == "FormulaItem" or lowered in {"formula", "equation"}:
        return DocumentNode(id=uuid4(), content=Equation(latex=node.text, is_block=True))
    if name == "CodeItem" or lowered in {"code", "code_block"}:
        language = str(node.metadata.get("language", "") or "")
        return DocumentNode(id=uuid4(), content=CodeBlock(code=node.text, language=language))
    if name == "PictureItem" or lowered in {"picture", "figure", "image"}:
        # Use associated caption if available, otherwise fall back to node text
        caption_text = node.metadata.get("caption_text", "") or node.text
        figure = Figure(caption_text=caption_text)
        if node.image_pil is not None:
            import io  # noqa: PLC0415

            buf = io.BytesIO()
            fmt = (node.image_format or "PNG").upper()
            if fmt not in {"JPEG", "PNG", "WEBP"}:
                fmt = "PNG"
            node.image_pil.save(buf, format=fmt)
            figure.image_base64 = buf.getvalue()
            figure.format = fmt
            figure.mimetype = f"image/{fmt.lower()}"
            figure.width = float(node.image_width or 0)
            figure.height = float(node.image_height or 0)
        return DocumentNode(id=uuid4(), content=figure)
    if name == "TextItem" or lowered in {"text", "paragraph", "caption"}:
        return _make_text_node(node)
    elif name == "GroupItem" and lowered == "unspecified":
        return DocumentNode(
            id=uuid4(),
            content=Paragraph(
                text=StyledText(runs=[TextRun(text=f"GroupItem with {node.label}")])
            ),
        )

    return _map_missing_node(node)

def _map_missing_node(node:BridgeNode):
    # ... existing mapping checks ...

    # Fallback for unmapped or custom Docling item types
    item_label = getattr(node, "label", "unknown")
    item_type = type(node).__name__

    # 1. Log a warning with detailed context for developer visibility
    _LOG.warning(
        "Unmapped Docling item encountered during mapping. "
        "Type: %s, Label: %s, Node ID: %s",
        item_type,
        item_label,
        getattr(node, "id", "N/A"),
    )

    # 2. Extract any raw text available on the unmapped node, or fallback to empty/clean text
    raw_text = getattr(node, "text", "") or getattr(node, "content", "") or ""

    # 3. Return a clean standard Paragraph node without debug noise
    return DocumentNode(
        id=uuid4(),
        content=Paragraph(
            text=StyledText(
                runs=[TextRun(text=str(raw_text))] if raw_text else []
            )
        ),
        metadata=getattr(node, "metadata", None),
    )

def _make_heading_node(node: BridgeNode, level: HeadingLevel) -> DocumentNode:
    text = node.text
    number = ""

    import re

    heading_re = re.compile(r"^((?:\d+\.)*\d+|[A-Z]\.|Appendix\s+[A-Z])\s+(.*)$")
    match = heading_re.match(text)
    if match:
        number = match.group(1)
        text = match.group(2)

    return DocumentNode(
        id=uuid4(),
        content=Heading(
            level=level,
            text=StyledText(runs=[TextRun(text=text, style=_inline_style(node))]),
            number=number,
        ),
    )


def _make_text_node(node: BridgeNode, role: str | None = None) -> DocumentNode:
    mapped = DocumentNode(
        id=uuid4(),
        content=TextItem(
            text=StyledText(runs=[TextRun(text=node.text, style=_inline_style(node))])
        ),
    )
    if role:
        mapped.metadata["role"] = role
    return mapped


def _make_list_item_node(node: BridgeNode) -> DocumentNode:
    style = _infer_list_style(node.text, node.label)
    return DocumentNode(
        id=uuid4(),
        content=ListBlock(
            style=style,
            items=[
                ListItem(
                    text=StyledText(runs=[TextRun(text=node.text, style=_inline_style(node))]),
                    checked=_list_item_checked(node.text),
                )
            ],
        ),
    )


def _list_item_checked(text: str) -> bool | None:
    """Derive the checked state of a checkbox-style list item."""
    import re

    if re.match(r"^\s*(?:\[[xX]\]|☑|✓)\s+", text):
        return True
    if re.match(r"^\s*(?:\[\s*\]|☐)\s+", text):
        return False
    return None


def _make_list_group_node(node: BridgeNode) -> DocumentNode:
    style = _infer_list_style(node.text, node.label)
    return DocumentNode(
        id=uuid4(),
        content=ListBlock(
            style=style,
            items=[],
        ),
    )


def _block_style(node: BridgeNode) -> BlockStyle | None:
    """Build a BlockStyle from a bridge node's PyMuPDF font metadata."""
    if not (node.font_name or node.font_size):
        return None
    return BlockStyle(
        font=FontInfo(
            name=node.font_name or "",
            size=node.font_size or 0.0,
            is_bold=node.is_bold,
            is_italic=node.is_italic,
            color=node.color_hex or "",
        )
    )


def _build_table_block(node: BridgeNode) -> TableBlock:
    """Build a TableBlock from the table's AI-TABLE_ROW/AI-TABLE_CELL children."""
    rows: list[TableRow] = []
    header_texts: list[str] = []
    max_col = 0

    for row_node in node.children:
        if row_node.metadata.get("role") != "AI-table_row":
            continue

        row_cells = [
            cell for cell in row_node.children if cell.metadata.get("role") == "AI-table_cell"
        ]
        row_cells.sort(key=lambda cell: int(cell.metadata.get("table_col_index", 0) or 0))

        cells: list[TableCell] = []
        row_is_header = False
        for cell_node in row_cells:
            is_header = bool(cell_node.metadata.get("is_header", False))
            col_idx = int(cell_node.metadata.get("table_col_index", 0) or 0)
            max_col = max(max_col, col_idx + 1)
            if is_header:
                row_is_header = True
                header_texts.append(cell_node.text)
            cells.append(
                TableCell(
                    content=[TextRun(text=cell_node.text, style=_inline_style(cell_node))],
                    row_span=int(cell_node.metadata.get("row_span", 1) or 1),
                    col_span=int(cell_node.metadata.get("col_span", 1) or 1),
                    header=is_header,
                    style=_block_style(cell_node),
                    metadata={
                        "table_row_index": int(cell_node.metadata.get("table_row_index", 0) or 0),
                        "table_col_index": col_idx,
                    },
                )
            )

        if cells:
            rows.append(
                TableRow(
                    cells=cells,
                    is_header=row_is_header,
                    metadata={
                        "table_row_index": int(row_node.metadata.get("table_row_index", 0) or 0),
                    },
                )
            )

    if not header_texts and rows:
        header_texts = ["".join(run.text for run in cell.content) for cell in rows[0].cells]
    column_count = max_col if max_col > 0 else max((len(row.cells) for row in rows), default=0)

    return TableBlock(
        rows=rows,
        headers=header_texts,
        row_count=len(rows),
        column_count=column_count,
    )


def _apply_common_attributes(mapped: DocumentNode, node: BridgeNode, source: str) -> None:
    mapped.page = node.page_no
    mapped.level = node.level
    mapped.column_no = node.column_no
    mapped.source = SourceLocation(
        file=source,
        page=node.page_no,
        element_ref=node.self_ref or "",
    )

    bbox = _bbox_from_bridge(node)
    if bbox is not None:
        mapped.bbox = bbox

    if node.font_name or node.font_size:
        mapped.style = BlockStyle(
            font=FontInfo(
                name=node.font_name or "",
                size=node.font_size or 0.0,
                is_bold=node.is_bold,
                is_italic=node.is_italic,
                color=node.color_hex or "",
            )
        )

    mapped.metadata.setdefault("label", node.label)
    if node.self_ref:
        mapped.metadata["docling_self_ref"] = node.self_ref
    if node.parent_cref:
        mapped.metadata["docling_parent_ref"] = node.parent_cref
    if node.is_synthetic:
        mapped.metadata["AI-synthetic"] = True
    if node.fitz_text:
        mapped.metadata["fitz_text"] = node.fitz_text


def _bbox_from_bridge(node: BridgeNode) -> BoundingBox | None:
    if node.norm_top == float("inf") or node.norm_left == float("inf"):
        return None

    page_width, page_height = _page_size_from_item(node.docling_item)
    x = node.norm_left * page_width if page_width > 0.0 else node.norm_left
    y = node.norm_top * page_height if page_height > 0.0 else node.norm_top
    right = node.norm_right * page_width if page_width > 0.0 else node.norm_right
    bottom = node.norm_bottom * page_height if page_height > 0.0 else node.norm_bottom

    return BoundingBox(
        x=x,
        y=y,
        width=max(0.0, right - x),
        height=max(0.0, bottom - y),
        page_width=page_width,
        page_height=page_height,
    )


def _page_size_from_item(docling_item: object | None) -> tuple[float, float]:
    prov_list = getattr(docling_item, "prov", None) if docling_item is not None else None
    if not prov_list:
        return (0.0, 0.0)
    bbox = getattr(prov_list[0], "bbox", None)
    if bbox is None:
        return (0.0, 0.0)

    width = float(getattr(bbox, "r", 0.0) or 0.0) - float(getattr(bbox, "l", 0.0) or 0.0)
    height = float(getattr(bbox, "b", 0.0) or 0.0) - float(getattr(bbox, "t", 0.0) or 0.0)
    return (max(width, 0.0), max(height, 0.0))


def _inline_style(node: BridgeNode) -> InlineStyle:
    if not (node.font_name or node.font_size or node.is_bold or node.is_italic):
        return InlineStyle()
    return InlineStyle(
        font=FontInfo(
            name=node.font_name or "",
            size=node.font_size or 0.0,
            is_bold=node.is_bold,
            is_italic=node.is_italic,
            color=node.color_hex or "",
        )
    )


def _map_heading_level(docling_level: int) -> HeadingLevel:
    if docling_level <= 1:
        return HeadingLevel.CHAPTER
    if docling_level == 2:
        return HeadingLevel.SECTION
    if docling_level == 3:
        return HeadingLevel.SUBSECTION
    return HeadingLevel.SUBSUBSECTION


def _infer_list_style(text: str, label: str) -> ListStyle:
    import re

    lowered = label.lower()
    if "checkbox" in lowered:
        return ListStyle.CHECKBOX
    if re.match(r"^\s*(?:\[[xX ]\]|☐|☑|✓)\s+", text):
        return ListStyle.CHECKBOX
    if re.match(r"^\s*\d+[.)]\s+", text):
        return ListStyle.NUMBERED
    if re.match(r"^\s*(?=[IVXLCDMivxlcdm]{2,}[.)])[IVXLCDMivxlcdm]+[.)]\s+", text):
        return ListStyle.ROMAN
    if re.match(r"^\s*[A-Za-z][.)]\s+", text):
        return ListStyle.ALPHA
    return ListStyle.BULLET


def _assign_global_dfs_sequence(root: DocumentNode) -> None:
    next_seq = 0

    def walk(node: DocumentNode) -> None:
        nonlocal next_seq
        node.seq = next_seq
        next_seq += 1
        for child in node.children:
            walk(child)

    walk(root)


def _hydrate_list_groups(root: DocumentNode) -> None:
    def process(node: DocumentNode) -> None:
        if isinstance(node.content, ListBlock):
            kept: list[DocumentNode] = []
            for child in node.children:
                if isinstance(child.content, ListBlock) and len(child.content.items) == 1:
                    if not node.content.items:
                        node.content = node.content.model_copy(
                            update={"style": child.content.style}
                        )
                    if node.style is None and child.style is not None:
                        node.style = child.style.model_copy(deep=True)

                    # Re-parent nested sub-lists onto the group before dropping
                    # the item wrapper so nesting is preserved.
                    for grandchild in child.children:
                        grandchild.parent_id = node.id
                        kept.append(grandchild)

                    node.content.items.append(child.content.items[0])
                else:
                    kept.append(child)
            node.children = kept

        for child in node.children:
            process(child)

    process(root)


def map_correlated_item(*_args: object, **_kwargs: object) -> DocumentNode:
    """Compatibility stub retained for external imports/tests.

    The parser2 pipeline now uses bridge-tree mapping instead of direct
    item-level mapping.
    """
    raise RuntimeError("map_correlated_item is no longer used; build via BridgeDocument")

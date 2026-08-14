"""Standalone Driver Script to test scrape_url_to_canonical_document."""

# Standard Pytest sentinel to ignore this module for test collection
__test__ = False

# Custom sentinel for internal code generators / static analysis tools
__EXCLUDE_FROM_ANALYSIS__ = True

import asyncio
import json
import logging
import sys
from pathlib import Path

from learning_platform import DocumentEnvelope
# Import the main pipeline function and models
# Ensure your PYTHONPATH includes the project root directory
from learning_platform.models.document import TableOfContents
from learning_platform.stages.html_parser.playwright_bs_parser import (
    scrape_url_to_canonical_document,
)

# Configure logging to inspect execution details in real time
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
_LOG = logging.getLogger("standalone_test")



async def main():
    # Target URL for testing (change to any doc/article page)
    test_url = "https://platform.claude.com/docs/en/intro"

    # Toggle single-page mode vs multi-page crawling
    walk_child_pages = True  # Set to True to test multi-page TOC & crawling

    _LOG.info("=== Starting Standalone Pipeline Test ===")
    _LOG.info("URL: %s", test_url)
    _LOG.info("Walk Child Pages: %s", walk_child_pages)

    try:
        # 1. Execute full scraper pipeline
        doc_envelope : DocumentEnvelope = await scrape_url_to_canonical_document(
            url=test_url,
            walk_child_pages=walk_child_pages,
        )

        if doc_envelope.documents is not None:
            for canonical_doc in doc_envelope.documents:

                # 2. Inspect Extracted Results
                print("\n" + "=" * 60)
                print("CANONICAL DOCUMENT SUMMARY")
                print("=" * 60)
                #print(f"Title       : {canonical_doc.title}")
                print(f"Source      : {canonical_doc.source}")
                print(f"Total Nodes : {len(canonical_doc.nodes)}")
                print(f"Node Map    : {len(canonical_doc.node_map)} indexed entries")
                print("=" * 60 + "\n")

                # 3. Print Extracted Table of Contents (if present)
                toc_nodes = [
                    node for node in canonical_doc.nodes if isinstance(node.content, TableOfContents)
                ]

                print(f"Found {len(toc_nodes)} Table of Contents block(s):")
                for idx, toc_node in enumerate(toc_nodes, 1):
                    toc_content: TableOfContents = toc_node.content
                    print(f"\n--- TOC #{idx} (Node ID: {toc_node.id}) ---")
                    for entry in toc_content.entries:
                        indent = "  " * entry.indent_level
                        print(f"{indent}- {entry.label} (Node Ref: {entry.node_id})")

                # 4. Preview sample content nodes
                print("\n" + "=" * 60)
                print("FIRST 5 CONTENT NODES PREVIEW")
                print("=" * 60)
                for i, node in enumerate(canonical_doc.nodes[:5]):
                    block_type = getattr(node.content, "type", type(node.content).__name__)
                    print(f"[{i}] UUID: {node.id} | Parent: {node.parent_id} | Type: {block_type}")

        # 5. Optional: Dump full JSON model to disk for inspection
        #output_file = Path("test_output.json")
        #output_file.write_text(json.dumps(canonical_doc.model_dump(mode="json"), indent=2))
        #_LOG.info("Saved complete CanonicalDocument output to %s", output_file.resolve())

    except Exception as e:
        _LOG.error("Test failed with exception:", exc_info=e)
        sys.exit(1)


if __name__ == "__main__": # pragma: no cover
    asyncio.run(main())

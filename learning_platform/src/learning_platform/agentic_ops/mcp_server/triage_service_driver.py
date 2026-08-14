import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from learning_platform.agentic_ops.mcp_server.full_triage_reporting_service import (
    FullTreeTriageReportingService,
)
from learning_platform.agentic_ops.mcp_server.open_bao import get_effective_db_url


async def main():
    # Vault-ready: uses BAO_ADDR/ROLE_ID/SECRET_ID if set, else DATABASE_URL
    database_url = get_effective_db_url()
    # 2. Instantiate your Async Engine core
    engine = create_async_engine(
        database_url,
        echo=False,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
    )

    # 3. Configure the session factory
    async_session_factory = async_sessionmaker(engine, expire_on_commit=False)

    print("🔌 Opening async session tracking layer...")
    async with async_session_factory() as session:
        # Pass your live AsyncSession context directly into our service
        tree_crawler = FullTreeTriageReportingService()

        try:
            # Step 1: Await our network schema initialization sequence
            await tree_crawler.boot_up(session)

            print("\n--- Triggering Live Async Structural Context Sweep ---")
            # Step 2: Await our bidirectional tree data crawl
            complete_dataset = await tree_crawler.fetch_full_tree_context(
                session,
                start_table="lp_document_process",
                start_ids=[
                    "9d0d75e4-4a80-4499-a864-b73d8d49df9a",
                    "b1144623-20ad-4d28-8e31-8f80f6a6d6e4",
                ],
            )

            print("\n📬 --- Extraction Payload Summary ---")
            print(json.dumps(complete_dataset, indent=2, default=str))

        except Exception as e:
            import traceback

            print(f"\n💥 Async processing execution error:")
            traceback.print_exc()

    # Clean engine shutdown teardown boundary lifecycle cleanup
    await engine.dispose()


if __name__ == "__main__":
    # 4. Trigger our async entry loop orchestrator
    asyncio.run(main())

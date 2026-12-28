from contextlib import aclosing

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.config.settings import settings

CHECKPOINT_DATABASE = settings.CHECKPOINT_DATABASE


async def get_checkpointer():
    # AsyncSqliteSaver enables WAL mode on its own connection.
    async with AsyncSqliteSaver.from_conn_string(
        CHECKPOINT_DATABASE
    ) as checkpointer:
        yield checkpointer


async def thread_has_checkpoint(thread_id: str) -> bool:
    """True if any checkpoint is saved for the thread (in any namespace).

    Read-only. Errors are raised, never reported as "no checkpoint". The
    checkpointer connection is closed before returning.
    """
    async with aclosing(get_checkpointer()) as checkpointers:
        async for checkpointer in checkpointers:
            async for _ in checkpointer.alist(
                {"configurable": {"thread_id": thread_id}},
                limit=1
            ):
                return True
            return False

    raise RuntimeError("Checkpointer was not available")

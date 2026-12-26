"""Wait for opaque providers without copying their exception details to callers."""
import asyncio


class ProviderFailure(RuntimeError):
    """No provider message, traceback or credential is attached to this error."""


async def private_result(operation):
    # A caller may supply a third-party adapter with its own exception types.
    # Always join the child, including on cancellation. Do not chain its error.
    result, = await asyncio.gather(operation, return_exceptions=True)
    if isinstance(result, asyncio.CancelledError):
        raise result
    if isinstance(result, TimeoutError):
        raise TimeoutError
    if isinstance(result, Exception):
        raise ProviderFailure
    return result

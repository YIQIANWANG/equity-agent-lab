import uvicorn

from .app import create_app


if __name__ == "__main__":
    # An open chat stream must not block lifespan shutdown and orphan the DSH process.
    uvicorn.run(create_app(), host="127.0.0.1", port=8765, access_log=False, proxy_headers=False,
                timeout_graceful_shutdown=2)

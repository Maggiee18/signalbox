"""Starts the server: python -m signalbox"""

import os

import uvicorn

from signalbox import logs
from signalbox.app import create_app

if __name__ == "__main__":
    logs.configure()
    # No access log: it would print whatever a caller puts in the address.
    uvicorn.run(create_app(), host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8080")),
                log_config=None, access_log=False, server_header=False)

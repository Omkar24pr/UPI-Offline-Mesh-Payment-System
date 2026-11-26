"""Start the server:  python run.py   then open http://localhost:8080"""

import threading
import time
import webbrowser

import uvicorn

from upimesh import config
from upimesh.api import create_app

app = create_app()


def _open_browser(port: int) -> None:
    """Wait for the server to be ready, then open the browser."""
    import socket
    for _ in range(20):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.3)
    webbrowser.open(f"http://localhost:{port}")


if __name__ == "__main__":
    print(f"\n  📡 UPI Offline Mesh running → http://localhost:{config.PORT}")
    print(f"  📖 Swagger docs            → http://localhost:{config.PORT}/docs")
    print(f"\n  Press Ctrl+C to stop.\n")

    threading.Thread(target=_open_browser, args=(config.PORT,), daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=config.PORT, log_level="info")

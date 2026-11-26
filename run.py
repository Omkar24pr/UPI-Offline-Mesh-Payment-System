"""Start the server:  python run.py   then open http://localhost:8080"""

import uvicorn

from upimesh import config
from upimesh.api import create_app

app = create_app()

if __name__ == "__main__":
    print(f"\n  📡 UPI Offline Mesh running → http://localhost:{config.PORT}\n")
    uvicorn.run(app, host="0.0.0.0", port=config.PORT, log_level="warning")

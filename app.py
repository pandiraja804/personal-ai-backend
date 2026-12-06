"""Backend entry point.

Run:  venv\\Scripts\\python app.py
or:   venv\\Scripts\\flask --app app run

In development the auto-reloader is ON by default, so saved code changes are picked up
without a manual restart (a long-running server on stale code caused wrong import metadata).
Set FLASK_RELOAD=false to disable it; production defaults to off.
"""
import os

from app import create_app  # importing loads .env

if __name__ == "__main__":
    # Decide before create_app(): the scheduler reads FLASK_RELOAD to run only in the reloader's
    # child process (WERKZEUG_RUN_MAIN=true), never in the watcher parent.
    default_reload = "true" if os.getenv("FLASK_ENV", "development") == "development" else "false"
    os.environ["FLASK_RELOAD"] = os.getenv("FLASK_RELOAD", default_reload).lower()

app = create_app()

if __name__ == "__main__":
    # Production (e.g. Render) must listen on all interfaces and on the platform-assigned $PORT;
    # local development stays on loopback. HOST/PORT env vars always win.
    default_host = "0.0.0.0" if os.getenv("FLASK_ENV", "development") == "production" else "127.0.0.1"
    app.run(host=os.getenv("HOST", default_host), port=int(os.getenv("PORT", "5000")),
            debug=app.config.get("DEBUG", False), use_reloader=os.environ["FLASK_RELOAD"] == "true")

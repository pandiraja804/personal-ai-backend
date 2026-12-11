"""Blueprint registration. All APIs are served under /api/v1."""
from flask import Flask

API_PREFIX = "/api/v1"


def register_blueprints(app: Flask) -> None:
    from .activity_routes import bp as activity_bp
    from .auth_routes import bp as auth_bp
    from .assistant_routes import bp as assistant_bp
    from .chat_routes import bp as chat_bp
    from .english_grammar_routes import bp as english_grammar_bp
    from .english_routes import bp as english_bp
    from .health_routes import bp as health_bp
    from .memory_routes import bp as memory_bp
    from .notification_routes import bp as notification_bp
    from .productivity_routes import bp as productivity_bp
    from .schedule_routes import bp as schedule_bp

    for bp in (health_bp, auth_bp, chat_bp, schedule_bp, activity_bp, assistant_bp, productivity_bp, memory_bp,
               notification_bp, english_bp, english_grammar_bp):
        app.register_blueprint(bp, url_prefix=API_PREFIX)

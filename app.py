import os
from pathlib import Path

from flask import Flask, g, session

from auth import auth_bp, get_csrf_token
from config import Config
from db import close_db, get_db, init_db
from portal import portal_bp
from translations import TRANSLATIONS, get_lang_text


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the KaamSetu Flask application."""
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)

    app.teardown_appcontext(close_db)

    @app.before_request
    def load_request_context() -> None:
        user_id = session.get("user_id")
        if user_id:
            db = get_db()
            g.current_user = db.execute(
                "SELECT id, role, full_name, mobile, location, is_verified FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if g.current_user is None:
                session.pop("user_id", None)
                session.pop("user_role", None)
        else:
            g.current_user = None

        lang = session.get("lang", "en")
        if lang not in ("en", "kn"):
            lang = "en"
        g.lang = lang

    @app.context_processor
    def inject_globals() -> dict:
        lang = getattr(g, "lang", "en")
        return {
            "current_user": getattr(g, "current_user", None),
            "csrf_token": get_csrf_token,
            "lang": lang,
            "t": get_lang_text(lang),
            "translations_json": TRANSLATIONS,
        }

    app.register_blueprint(auth_bp)
    app.register_blueprint(portal_bp)

    with app.app_context():
        init_db()

    return app


if __name__ == "__main__":
    application = create_app()
    port = int(os.environ.get("PORT", 5000))
    application.run(host="127.0.0.1", port=port, debug=True)

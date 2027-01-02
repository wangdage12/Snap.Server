from flask import Flask
from pathlib import Path
from app.config import Config
from app.config_loader import config_loader
from app.extensions import init_mongo

def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)
    app.secret_key = Config.SECRET_KEY

    init_mongo(Config.MONGO_URI, Config.ISTEST_MODE)

    # 注册蓝图
    from routes.announcement import announcement_bp
    from routes.auth import auth_bp
    from routes.gacha_log import gacha_log_bp
    from routes.achievement import achievement_bp
    from routes.share import share_bp
    from routes.web_api import web_api_bp
    from routes.misc import misc_bp
    from routes.download_resource import download_resource_bp
    from routes.metadata import metadata_bp
    from routes.users import users_bp
    from routes.workspace import workspace_bp
    from services.metadata_service import MetadataService

    data_dir = Path(config_loader.get('METADATA.DATA_DIR', 'metadata-data'))
    if not data_dir.is_absolute():
        data_dir = Path(app.root_path).parent / data_dir
    metadata = MetadataService(data_dir)
    app.extensions['metadata'] = metadata
    if not Config.ISTEST_MODE:
        metadata.start_scheduler()

    app.register_blueprint(announcement_bp, url_prefix="/Announcement")
    app.register_blueprint(auth_bp)
    app.register_blueprint(gacha_log_bp)
    app.register_blueprint(achievement_bp)
    app.register_blueprint(share_bp)
    app.register_blueprint(web_api_bp)
    app.register_blueprint(misc_bp)
    app.register_blueprint(download_resource_bp)
    app.register_blueprint(metadata_bp)
    app.register_blueprint(users_bp)
    app.register_blueprint(workspace_bp, url_prefix="/web-api/workspace")

    # CORS
    @app.after_request
    def after_request(response):
        response.headers.add('Access-Control-Allow-Origin', '*')
        response.headers.add('Access-Control-Allow-Headers', 'Content-Type,Authorization')
        response.headers.add('Access-Control-Allow-Methods', 'GET,PUT,POST,DELETE,OPTIONS')
        return response

    return app

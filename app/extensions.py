import logging
import coloredlogs
import secrets
import string
from pymongo.mongo_client import MongoClient
from pymongo.errors import OperationFailure
from pymongo.server_api import ServerApi
from app.config_loader import config_loader

logger = logging.getLogger("app")
coloredlogs.install(level=config_loader.LOGGING_LEVEL, logger=logger, fmt=config_loader.LOGGING_FORMAT)

client = None
unique_email_index_ready = False


class EmailWritesUnavailable(RuntimeError):
    pass


def require_unique_email_index():
    if not unique_email_index_ready:
        raise EmailWritesUnavailable()

def init_mongo(uri: str, test_mode=False):
    global client, unique_email_index_ready
    unique_email_index_ready = False
    if test_mode:
        logger.info("Running in test mode, skipping MongoDB connection")
        return
    
    client = MongoClient(uri, server_api=ServerApi('1'))

    try:
        client.admin.command('ping')
        logger.info("MongoDB connected successfully")
    except Exception as e:
        logger.error(f"MongoDB connection failed: {e}")
        raise

    client.ht_server.web_login_codes.create_index("expires_at", expireAfterSeconds=0)
    client.ht_server.shares.create_index("expires_at", expireAfterSeconds=0)

    try:
        client.ht_server.users.create_index("email", unique=True, sparse=True)
    except OperationFailure as error:
        if error.code not in (85, 86, 11000):
            raise
        unique_email_index_ready = any(
            list(index["key"].items()) == [("email", 1)]
            and index.get("unique") is True
            and "partialFilterExpression" not in index
            for index in client.ht_server.users.list_indexes()
        )
        if not unique_email_index_ready:
            logger.error("Account creation and email changes are disabled. Resolve duplicate emails or conflicting indexes and restart.")
    else:
        unique_email_index_ready = True

def generate_code(length=6) -> str:
    """生成数字验证码"""
    return ''.join(secrets.choice('0123456789') for _ in range(length))

def generate_numeric_id(length=8) -> str:
    """生成数字ID"""
    return ''.join(secrets.choice(string.digits) for _ in range(length))

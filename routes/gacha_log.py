from flask import Blueprint, request, jsonify
from pymongo.errors import PyMongoError
from app.utils.jwt_utils import verify_token
from services.auth_service import get_user_by_id
from services.gacha_log_service import (
    get_gacha_log_entries, get_gacha_log_end_ids, upload_gacha_log, 
    retrieve_gacha_log, delete_gacha_log
)
from app.extensions import logger

gacha_log_bp = Blueprint("gacha_log", __name__)


@gacha_log_bp.errorhandler(PyMongoError)
def gacha_database_unavailable(error):
    logger.warning("Gacha log database request failed: %s", type(error).__name__)
    return jsonify(retcode=1, message="祈愿记录服务暂不可用，请重试\nGacha log service unavailable, please retry", data=None), 503


def authenticated_user_id():
    token = request.headers.get('Authorization', '').replace('Bearer ', '')
    user_id = verify_token(token)
    return user_id if user_id and get_user_by_id(user_id) else None


@gacha_log_bp.route('/GachaLog/Statistics/Distribution/<distributionType>', methods=['GET'])
def gacha_log_statistics_distribution(distributionType):
    """获取祈愿记录统计分布"""
    return jsonify({
        "retcode": 0,
        "message": "success",
        "data": {
            "TotalValidPulls": 0,
            "Distribution": []
        }
    })


@gacha_log_bp.route('/GachaLog/Entries', methods=['GET'])
def gacha_log_entries():
    """获取用户的祈愿记录条目列表"""
    user_id = authenticated_user_id()
    
    if not user_id:
        logger.warning("Invalid or expired token")
        return jsonify({
            "retcode": 1,
            "message": "登录无效，请重新登录\nPlease login again",
            "data": None
        }), 401
    
    entries = get_gacha_log_entries(user_id)
    logger.info(f"Gacha log entries retrieved for user_id: {user_id}")
    logger.debug(f"Entries: {entries}")
    
    return jsonify({
        "retcode": 0,
        "message": "success",
        "data": entries
    })


@gacha_log_bp.route('/GachaLog/EndIds', methods=['GET'])
def gacha_log_end_ids():
    """获取指定 UID 用户的祈愿记录最新 ID"""
    user_id = authenticated_user_id()
    
    if not user_id:
        logger.warning("Invalid or expired token")
        return jsonify({
            "retcode": 1,
            "message": "登录无效，请重新登录\nPlease login again",
            "data": None
        }), 401
    
    uid = request.args.get('Uid', '')
    end_ids = get_gacha_log_end_ids(user_id, uid)
    
    logger.info(f"Gacha log end IDs retrieved for user_id: {user_id}, uid: {uid}")
    logger.debug(f"End IDs: {end_ids}")
    
    return jsonify({
        "retcode": 0,
        "message": "success",
        "data": end_ids
    })


@gacha_log_bp.route('/GachaLog/Upload', methods=['POST'])
def gacha_log_upload():
    """上传祈愿记录"""
    user_id = authenticated_user_id()
    
    if not user_id:
        logger.warning("Invalid or expired token")
        return jsonify({
            "retcode": 1,
            "message": "登录无效，请重新登录\nPlease login again",
            "data": None
        }), 401
    
    data = request.get_json()
    uid = data.get('Uid', '')
    items = data.get('Items', [])
    
    message = upload_gacha_log(user_id, uid, items)
    logger.info(f"Gacha log upload for user_id: {user_id}, uid: {uid}")
    
    return jsonify({
        "retcode": 0,
        "message": message,
        "data": None
    })


@gacha_log_bp.route('/GachaLog/Retrieve', methods=['POST'])
def gacha_log_retrieve():
    """从云端检索用户的祈愿记录数据"""
    user_id = authenticated_user_id()
    
    if not user_id:
        logger.warning("Invalid or expired token")
        return jsonify({
            "retcode": 1,
            "message": "登录无效，请重新登录\nPlease login again",
            "data": None
        }), 401
    
    data = request.get_json()
    uid = data.get('Uid', '')
    end_ids = data.get('EndIds', {})
    
    filtered_items = retrieve_gacha_log(user_id, uid, end_ids)
    logger.info(f"Gacha log retrieved for user_id: {user_id}, uid: {uid}, items count: {len(filtered_items)}")
    logger.debug(f"end_ids: {end_ids}")
    
    return jsonify({
        "retcode": 0,
        "message": f"获取成功，共获取 {len(filtered_items)} 条记录\nRetrieval successful, {len(filtered_items)} records retrieved",
        "data": filtered_items
    })


@gacha_log_bp.route('/GachaLog/Delete', methods=['GET'])
def gacha_log_delete():
    """删除用户的祈愿记录"""
    user_id = authenticated_user_id()
    
    if not user_id:
        logger.warning("Invalid or expired token")
        return jsonify({
            "retcode": 1,
            "message": "登录无效，请重新登录\nPlease login again",
            "data": None
        }), 401
    
    uid = request.args.get('Uid', '')
    success = delete_gacha_log(user_id, uid)
    
    if success:
        logger.info(f"Gacha log deleted for user_id: {user_id}, uid: {uid}")
        return jsonify({
            "retcode": 0,
            "message": "成功删除祈愿记录\nGacha log deleted successfully",
            "data": None
        })
    else:
        logger.info(f"No gacha log found to delete for user_id: {user_id}, uid: {uid}")
        return jsonify({
            "retcode": 2,
            "message": "未找到祈愿记录以供删除\nNo gacha log found to delete",
            "data": None
        })

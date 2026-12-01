ERROR_CODES = {
    'ERR_UNAUTHORIZED': {'message': '未登录', 'status': 401},
    'ERR_FORBIDDEN': {'message': '无权限', 'status': 403},
    'ERR_NOT_FOUND': {'message': '资源不存在', 'status': 404},
    'ERR_BAD_REQUEST': {'message': '请求参数错误', 'status': 400},
    'ERR_USER_EXISTS': {'message': '用户已存在', 'status': 409},
    'ERR_WEAK_PASSWORD': {'message': '密码强度不足', 'status': 400},
    'ERR_CSRF': {'message': 'CSRF 验证失败', 'status': 403},
    'ERR_FILE_NOT_FOUND': {'message': '文件不存在', 'status': 404},
    'ERR_PATH_NOT_ALLOWED': {'message': '路径不在允许范围内', 'status': 403},
    'ERR_SERVICE_UNAVAILABLE': {'message': '服务不可用', 'status': 503},
    'ERR_INTERNAL': {'message': '服务器内部错误', 'status': 500},
}


def error_response(code, extra=None):
    """生成统一格式的错误响应"""
    from flask import jsonify
    err = ERROR_CODES.get(code, ERROR_CODES['ERR_INTERNAL'])
    resp = {'error': err['message'], 'code': code}
    if extra:
        resp.update(extra)
    return jsonify(resp), err['status']

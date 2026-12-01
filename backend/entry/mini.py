from flask import Flask, request, jsonify

app = Flask(__name__)

# 临时内存存储
users = {}

@app.route('/api/admin/users')
def list_users():
    return jsonify([{"username": k, **v} for k, v in users.items()])

@app.route('/api/admin/users/<username>')
def get_user(username):
    if username in users:
        return jsonify({"username": username, **users[username]})
    return jsonify({"error": "用户不存在"}), 404

@app.route('/api/admin/users/add', methods=['POST'])
def add_user():
    data = request.get_json(force=True)
    uname = data['username']
    pwd = data.get('password', '<REDACTED_WEAK_VALUE>')
    perms = data.get('permissions', {})
    paths = data.get('paths', '')
    users[uname] = {
        'password': pwd,
        'permissions': perms,
        'allowed_paths': [p.strip() for p in paths.split(';') if p.strip()]
    }
    return jsonify({"success": True})

@app.route('/api/admin/users/edit', methods=['POST'])
def edit_user():
    data = request.get_json(force=True)
    uname = data['username']
    if uname not in users:
        return jsonify({"error": "用户不存在"}), 404
    if 'permissions' in data:
        users[uname]['permissions'] = data['permissions']
    if 'paths' in data:
        users[uname]['allowed_paths'] = [p.strip() for p in data['paths'].split(';') if p.strip()]
    return jsonify({"success": True})

@app.route('/api/admin/users/delete', methods=['POST'])
def delete_user():
    data = request.get_json(force=True)
    uname = data['username']
    if uname in users:
        del users[uname]
    return jsonify({"success": True})

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)
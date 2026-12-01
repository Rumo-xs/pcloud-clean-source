"""批量替换 backend/ 下所有 'join/...' 相对路径为 paths.py 常量。

运行方式：
    cd <APP_ROOT>
    .\\.venv\\Scripts\\python.exe fix_join_paths.py

安全措施：
1. 每个文件修改前自动备份为 .bak
2. 只处理精确匹配的字符串模式，不模糊替换
3. 自动在每个被修改文件中添加/更新 from src.base.paths import
4. 输出详细报告
"""
import os
import re
import shutil

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.join(PROJECT_ROOT, 'backend')


# ===== 替换规则 =====
# 每条规则: (编译后的正则, 替换模板, 该规则引入的常量名集合)
# 替换模板中 {C} 表示常量名占位（实际直接写常量名）
RULES = [
    # --- 单文件路径字面量 ---
    (re.compile(r"'join/guaxiao\.json'"), 'GUAXIAO_FILE', {'GUAXIAO_FILE'}),
    (re.compile(r'"join/guaxiao\.json"'), 'GUAXIAO_FILE', {'GUAXIAO_FILE'}),
    (re.compile(r"'join/cx_join/server_config\.json'"), 'SERVER_CONFIG_FILE', {'SERVER_CONFIG_FILE'}),
    (re.compile(r"'join/cx_join/filename_mapping\.json'"), 'FILENAME_MAPPING_FILE', {'FILENAME_MAPPING_FILE'}),
    (re.compile(r"'join/cx_join/file_security\.json'"), 'FILE_SECURITY_FILE', {'FILE_SECURITY_FILE'}),
    (re.compile(r"'join/cx_join/users\.json'"), 'CX_USERS_FILE', {'CX_USERS_FILE'}),
    (re.compile(r"'join/user_join/users\.json'"), 'USER_JOIN_USERS_FILE', {'USER_JOIN_USERS_FILE'}),
    (re.compile(r"'join/session_key\.json'"), 'SESSION_KEY_FILE', {'SESSION_KEY_FILE'}),
    (re.compile(r"'join/shares\.json'"), 'SHARES_FILE', {'SHARES_FILE'}),
    (re.compile(r"'join/scan_status\.json'"), 'SCAN_STATUS_FILE', {'SCAN_STATUS_FILE'}),

    # --- os.path.join('join', 'xxx', ...) → os.path.join(JOIN_XXX_DIR, ...) ---
    # user_data
    (re.compile(r"os\.path\.join\('join',\s*'user_data'"), 'os.path.join(JOIN_USER_DATA_DIR', {'JOIN_USER_DATA_DIR'}),
    (re.compile(r"os\.path\.join\('join',\s*\"user_data\""), 'os.path.join(JOIN_USER_DATA_DIR', {'JOIN_USER_DATA_DIR'}),
    # cx_join
    (re.compile(r"os\.path\.join\('join',\s*'cx_join'"), 'os.path.join(JOIN_CX_DIR', {'JOIN_CX_DIR'}),
    # metadata 子目录（join/metadata）
    (re.compile(r"os\.path\.join\('join',\s*'metadata'\)"), 'os.path.join(JOIN_DIR, \'metadata\')', {'JOIN_DIR'}),
    # playlists.json
    (re.compile(r"os\.path\.join\('join',\s*'playlists\.json'\)"), 'PLAYLISTS_FILE', {'PLAYLISTS_FILE'}),
    # video_tags.json
    (re.compile(r"os\.path\.join\('join',\s*'video_tags\.json'\)"), 'VIDEO_TAGS_FILE', {'VIDEO_TAGS_FILE'}),
    # user_filter_presets
    (re.compile(r"os\.path\.join\('join',\s*'user_filter_presets'\)"), 'USER_FILTER_PRESETS_DIR', {'USER_FILTER_PRESETS_DIR'}),

    # --- 函数默认参数 base_dir='join' → base_dir=JOIN_DIR ---
    (re.compile(r"base_dir='join'"), 'base_dir=JOIN_DIR', {'JOIN_DIR'}),

    # --- aria2_manager 特殊处理 ---
    (re.compile(r"os\.path\.join\(self\.base_path,\s*'join'\)"), 'JOIN_DIR', {'JOIN_DIR'}),
    (re.compile(r"os\.path\.join\(self\.base_path,\s*'join',\s*'dht\.dat'\)"), 'ARIA2_DHT_FILE', {'ARIA2_DHT_FILE'}),
    (re.compile(r"os\.path\.join\(app_dir,\s*'join',\s*'cx_join',\s*'temp'\)"), 'CX_TEMP_DIR', {'CX_TEMP_DIR'}),

    # --- env_diagnoser 列表中的字符串 ---
    (re.compile(r"\('join/cx_join/server_config\.json',\s*'服务器配置',\s*True\)"),
     '(SERVER_CONFIG_FILE, \'服务器配置\', True)', {'SERVER_CONFIG_FILE'}),
    (re.compile(r"\('join/user_join/users\.json',\s*'用户数据',\s*False\)"),
     '(USER_JOIN_USERS_FILE, \'用户数据\', False)', {'USER_JOIN_USERS_FILE'}),
    (re.compile(r"\('join/session_key\.json',\s*'Session密钥',\s*True\)"),
     '(SESSION_KEY_FILE, \'Session密钥\', True)', {'SESSION_KEY_FILE'}),
]


def find_py_files():
    """遍历 backend/ 下所有 .py 文件（排除 __pycache__）"""
    result = []
    for root, dirs, files in os.walk(BACKEND_DIR):
        if '__pycache__' in root:
            continue
        for f in files:
            if f.endswith('.py'):
                result.append(os.path.join(root, f))
    return result


def apply_rules(content):
    """对文件内容应用所有替换规则，返回 (新内容, 用到的常量集合, 替换次数)"""
    used_constants = set()
    total_replacements = 0
    new_content = content

    for pattern, replacement, constants in RULES:
        new_content, count = pattern.subn(replacement, new_content)
        if count > 0:
            used_constants.update(constants)
            total_replacements += count

    return new_content, used_constants, total_replacements


def ensure_import(content, constants):
    """确保文件中有对所需常量的 import。
    策略：
    1. 如果文件已有 from src.base.paths import (...)，解析已有名字，追加缺失的
    2. 如果文件已有 from src.base.paths import XXX（单行），转为多行并追加
    3. 如果没有，在第一个 import/from 语句前插入
    """
    if not constants:
        return content

    # 检查是否已有 paths import（多行括号形式）
    multi_pattern = re.compile(
        r'from\s+src\.base\.paths\s+import\s*\(([^)]+)\)',
        re.DOTALL
    )
    multi_match = multi_pattern.search(content)
    if multi_match:
        # 解析已导入的常量
        existing = set(re.findall(r'[A-Z_]+', multi_match.group(1)))
        missing = constants - existing
        if not missing:
            return content
        # 在括号内追加缺失常量
        old_block = multi_match.group(0)
        existing_list = [line.strip().rstrip(',') for line in multi_match.group(1).strip().split('\n') if line.strip()]
        for c in sorted(missing):
            existing_list.append(f'    {c},')
        new_block = 'from src.base.paths import (\n' + '\n'.join(existing_list) + '\n)'
        return content[:multi_match.start()] + new_block + content[multi_match.end():]

    # 检查单行 import
    single_pattern = re.compile(r'from\s+src\.base\.paths\s+import\s+([^\n(]+(?:\([^)]*\))?)')
    single_match = single_pattern.search(content)
    if single_match:
        existing = set(re.findall(r'[A-Z_]+', single_match.group(1)))
        missing = constants - existing
        if not missing:
            return content
        old_line = single_match.group(0)
        all_consts = sorted(existing | constants)
        if len(all_consts) <= 3:
            new_line = f"from src.base.paths import {', '.join(all_consts)}"
        else:
            new_line = 'from src.base.paths import (\n' + '\n'.join(f'    {c},' for c in all_consts) + '\n)'
        return content[:single_match.start()] + new_line + content[single_match.end():]

    # 没有 paths import，在第一个 import/from 语句前插入
    import_pattern = re.compile(r'^(?:import\s|from\s\s*)', re.MULTILINE)
    m = import_pattern.search(content)
    all_consts = sorted(constants)
    if len(all_consts) <= 3:
        import_line = f"from src.base.paths import {', '.join(all_consts)}\n"
    else:
        import_line = 'from src.base.paths import (\n' + '\n'.join(f'    {c},' for c in all_consts) + '\n)\n'

    if m:
        # 在第一个 import 前插入
        return content[:m.start()] + import_line + content[m.start():]
    else:
        # 没有 import 语句，在文件开头插入
        return import_line + content


def process_file(filepath):
    """处理单个文件，返回 (是否修改, 替换次数, 用到的常量)"""
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()

    new_content, constants, count = apply_rules(content)

    if count == 0:
        return False, 0, set()

    # 确保 import
    new_content = ensure_import(new_content, constants)

    # 备份
    bak_path = filepath + '.bak'
    shutil.copy2(filepath, bak_path)

    # 写入
    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(new_content)

    return True, count, constants


def main():
    print('=' * 60)
    print('批量替换 join/ 相对路径 → paths.py 常量')
    print('=' * 60)
    print(f'扫描目录: {BACKEND_DIR}')
    print()

    py_files = find_py_files()
    print(f'找到 {len(py_files)} 个 .py 文件')
    print()

    modified_files = []
    total_replacements = 0

    for filepath in py_files:
        rel_path = os.path.relpath(filepath, PROJECT_ROOT)
        modified, count, constants = process_file(filepath)
        if modified:
            modified_files.append((rel_path, count, sorted(constants)))
            total_replacements += count
            const_str = ', '.join(sorted(constants))
            print(f'  [OK] {rel_path} ({count} 处, 常量: {const_str})')

    print()
    print('=' * 60)
    print(f'修改总计: {len(modified_files)} 个文件, {total_replacements} 处替换')
    print('=' * 60)

    if modified_files:
        print()
        print('所有被修改文件已备份为 .bak')
        print()
        print('下一步:')
        print('  1. 重启服务验证: .\\.venv\\Scripts\\python.exe web_main.py')
        print('  2. 如有问题可恢复: 将 .bak 改回 .py')
        print('  3. 验证通过后可删除 .bak: del /s *.bak')


if __name__ == '__main__':
    main()

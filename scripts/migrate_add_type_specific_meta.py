#!/usr/bin/env python3
"""迁移脚本：为现有 unified_inventory.db 添加 type_specific_meta 列。

用法：
    python scripts/migrate_add_type_specific_meta.py --username <用户名>

功能：
1. 检查 unified_files 表是否已有 type_specific_meta 列
2. 如果没有，执行 ALTER TABLE ADD COLUMN
3. 验证列添加成功

注意：
- 幂等操作，可多次运行
- 仅影响 schema，不修改数据
"""
import os
import sys
import sqlite3
import argparse

# 添加项目根目录到路径
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from src.base.paths import JOIN_USER_DATA_DIR


def user_unified_inventory_db(username: str) -> str:
    """返回指定用户的统一文件库存 DB 路径。"""
    db_dir = os.path.join(JOIN_USER_DATA_DIR, username, 'unified_inventory')
    return os.path.join(db_dir, 'unified_inventory.db')


def migrate_add_column(username: str):
    """为 unified_files 表添加 type_specific_meta 列。"""
    db_path = user_unified_inventory_db(username)
    
    if not os.path.exists(db_path):
        print(f'数据库不存在: {db_path}')
        print('请先运行迁移脚本创建数据库：python scripts/migrate_to_unified.py')
        return False
    
    conn = sqlite3.connect(db_path)
    
    try:
        # 检查列是否已存在
        cursor = conn.execute("PRAGMA table_info(unified_files)")
        columns = [row[1] for row in cursor.fetchall()]
        
        if 'type_specific_meta' in columns:
            print(f'✓ 用户 [{username}] 的 unified_files 表已有 type_specific_meta 列，跳过')
            return True
        
        # 添加列
        print(f'正在为用户 [{username}] 添加 type_specific_meta 列...')
        conn.execute('ALTER TABLE unified_files ADD COLUMN type_specific_meta TEXT')
        conn.commit()
        
        # 验证
        cursor = conn.execute("PRAGMA table_info(unified_files)")
        columns = [row[1] for row in cursor.fetchall()]
        
        if 'type_specific_meta' in columns:
            print(f'✓ 用户 [{username}] 的 type_specific_meta 列添加成功')
            return True
        else:
            print(f'✗ 用户 [{username}] 的 type_specific_meta 列添加失败')
            return False
            
    except Exception as e:
        print(f'✗ 迁移失败: {e}')
        conn.rollback()
        return False
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description='为 unified_inventory.db 添加 type_specific_meta 列')
    parser.add_argument('--username', required=True, help='用户名')
    args = parser.parse_args()
    
    success = migrate_add_column(args.username)
    sys.exit(0 if success else 1)


if __name__ == '__main__':
    main()

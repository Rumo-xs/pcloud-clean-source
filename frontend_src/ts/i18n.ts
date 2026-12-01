/**
 * 前端国际化（i18n）——中英双语前端翻译表。
 *
 * ⚠️ 本文件是 `frontend/web/js/i18n.js` 的 TypeScript 源（唯一事实源）。
 *    编译产物原地覆盖 `frontend/web/js/i18n.js`，文件名/路径不变。
 *    逻辑与原 .js 100% 等价，仅做最小类型标注。
 */
window.i18n = {
    lang: 'zh',
    setLang(lang: string): void {
        this.lang = lang;
        localStorage.setItem('app_lang', lang);
        document.documentElement.lang = lang;
    },
    t(key: string): string {
        // 前端翻译表（与后端同步）
        const translations: Record<string, Record<string, string>> = {
            zh: {
                'login': '登录',
                'logout': '退出',
                'username': '用户名',
                'password': '密码',
                'file_manager': '文件管理',
                'video_library': '视频库',
                'gallery': '图片库',
                'comics': '漫画',
                'books': '电子书',
                'upload': '上传',
                'download': '下载',
                'delete': '删除',
                'rename': '重命名',
                'new_folder': '新建文件夹',
                'search': '搜索',
                'settings': '设置',
                'admin_panel': '管理面板',
                'users': '用户管理',
                'add_user': '添加用户',
                'edit_user': '编辑用户',
                'delete_user': '删除用户',
                'permissions': '权限',
                'save': '保存',
                'cancel': '取消',
                'confirm': '确认',
                'success': '成功',
                'error': '错误',
                'loading': '加载中...',
                'no_data': '暂无数据',
                'file_not_found': '文件不存在',
                'no_permission': '无权限',
                'continue_watch': '继续观看',
                'trash': '回收站',
                'playback_history': '播放历史',
                'system_monitor': '系统监控',
            },
            en: {
                'login': 'Login',
                'logout': 'Logout',
                'username': 'Username',
                'password': 'Password',
                'file_manager': 'Files',
                'video_library': 'Videos',
                'gallery': 'Gallery',
                'comics': 'Comics',
                'books': 'Books',
                'upload': 'Upload',
                'download': 'Download',
                'delete': 'Delete',
                'rename': 'Rename',
                'new_folder': 'New Folder',
                'search': 'Search',
                'settings': 'Settings',
                'admin_panel': 'Admin',
                'users': 'Users',
                'add_user': 'Add User',
                'edit_user': 'Edit User',
                'delete_user': 'Delete User',
                'permissions': 'Permissions',
                'save': 'Save',
                'cancel': 'Cancel',
                'confirm': 'Confirm',
                'success': 'Success',
                'error': 'Error',
                'loading': 'Loading...',
                'no_data': 'No data',
                'file_not_found': 'File not found',
                'no_permission': 'No permission',
                'continue_watch': 'Continue Watching',
                'trash': 'Trash',
                'playback_history': 'History',
                'system_monitor': 'Monitor',
            }
        };
        return (translations[this.lang] || {})[key] || key;
    },
    init(): void {
        this.setLang(localStorage.getItem('app_lang') || 'zh');
    }
};
window.i18n.init();

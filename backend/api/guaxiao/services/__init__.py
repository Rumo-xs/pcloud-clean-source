"""guaxiao 服务层聚合包。

7 个服务模块（纯工具，0 Flask 导入）：
- config:    guaxiao.json 读写+缓存+已刮削ID集合
- scanner:   VideoInfoExtractor 单例+目录扫描
- dynamic:   动态图组名校验+dynamics 数组维护
- poster:    图片下载+默认站点配置
- metadata:  表格导出表头/键
- name:      文件名清理+媒体编号提取+映射表
- translator:语言检测
"""

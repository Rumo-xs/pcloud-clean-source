# 延迟导入子包，避免 import src 时触发 torch 等重模块加载
# 各子包在使用时由调用方自行 import，如 from src.base.paths import PROJECT_ROOT
__all__ = [
    'base',
    'control',
    'core',
    'video',
    'guaxiao',
]

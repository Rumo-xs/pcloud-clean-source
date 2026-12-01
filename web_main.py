import sys, os, runpy
p = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, p)  # 项目根目录，让 src 包可被导入
from backend._venv_guard import ensure_venv
ensure_venv(enforce=__name__ == '__main__')
sys.path.insert(0, os.path.join(p, 'backend', 'entry'))
if __name__ == '__main__':
    runpy.run_path(os.path.join(p, 'backend', 'entry', 'web_main.py'), run_name='__main__')
else:
    from backend.entry.web_main import app  # noqa: F401

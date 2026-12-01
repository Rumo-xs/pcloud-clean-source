import sys, os, runpy
p = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, p)
from backend._venv_guard import ensure_venv
ensure_venv(enforce=__name__ == '__main__')
sys.path.insert(0, os.path.join(p, 'backend', 'entry'))
if __name__ == '__main__':
    runpy.run_path(os.path.join(p, 'backend', 'entry', 'gui_main.py'), run_name='__main__')

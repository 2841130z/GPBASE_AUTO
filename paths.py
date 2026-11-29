"""路径与资源解析 —— 兼容「源码运行」和「PyInstaller 打包」。

打包后：
    程序目录（exe 所在）
      ├─ bgm/  logo/  out/  logs/   ← 用户可见、可改
      └─ GPBase.exe
    字体、底图等只读资源打进 exe 内部（sys._MEIPASS）
"""
import os
import sys

FROZEN = getattr(sys, 'frozen', False)
MEIPASS = getattr(sys, '_MEIPASS', None)

# 程序目录：exe 所在目录；源码运行时是仓库目录
APP_DIR = os.path.dirname(sys.executable) if FROZEN else \
    os.path.dirname(os.path.abspath(__file__))

# 只读资源目录
RES_DIR = os.path.join(MEIPASS, 'resources') if (FROZEN and MEIPASS) \
    else os.path.join(APP_DIR, 'resources')


def res(*parts):
    """内置资源（字体、底图、默认 logo）。"""
    return os.path.join(RES_DIR, *parts)


def ext(*parts):
    """外部可改目录（bgm / logo / out / logs）。"""
    return os.path.join(APP_DIR, *parts)


def ensure_dirs():
    for d in ('bgm', 'logo', 'plates', 'out', 'logs'):
        os.makedirs(ext(d), exist_ok=True)


def _seed_dir(name, skip_ext=('.txt', '.gitkeep')):
    import shutil
    dst = ext(name)
    try:
        existing = [f for f in os.listdir(dst)
                    if not f.lower().endswith(skip_ext)]
    except OSError:
        return
    if existing:
        return
    src_dir = res(name)
    if not os.path.isdir(src_dir):
        return
    for f in os.listdir(src_dir):
        src = os.path.join(src_dir, f)
        if os.path.isfile(src):
            try:
                shutil.copyfile(src, os.path.join(dst, f))
            except Exception:
                pass


def seed_assets():
    """首次运行：把内置的片头素材放进 logo/，内置底图放进 plates/。"""
    _seed_dir('logo')
    _seed_dir('plates')


def open_folder(path):
    """在资源管理器里打开目录（跨平台兜底）。"""
    try:
        if os.name == 'nt':
            os.startfile(path)          # noqa: S606
        else:
            import subprocess
            subprocess.Popen(['xdg-open', path])
        return True
    except Exception:
        return False


def message_box(text, title='GP Base 生成器'):
    """打包成无控制台程序后，用系统弹窗报错。"""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, title, 0x10)
    except Exception:
        pass

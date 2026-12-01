import sys
import os
import re
import csv
import io
import json
import time
import threading
import subprocess
import platform
import logging
from datetime import datetime, timedelta

from PyQt5 import QtWidgets, QtCore, QtGui
from PyQt5.QtCore import Qt, QTimer, QThread, pyqtSignal
from PyQt5.QtWidgets import (
    QMainWindow, QWidget, QTabWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QTreeWidget, QTreeWidgetItem, QTextEdit,
    QComboBox, QCheckBox, QLineEdit, QFileDialog, QMessageBox,
    QGroupBox, QGridLayout, QSplitter, QListWidget, QListWidgetItem,
    QProgressBar, QHeaderView, QAbstractItemView,
    QDialog, QFormLayout, QDialogButtonBox, QScrollArea,
    QFrame, QSlider, QSpinBox, QTableWidget, QTableWidgetItem,
    QMenu, QAction, QSystemTrayIcon
)

from src.base.config.config_manager import ConfigManager
from src.control.access.user_manager import UserManager
from src.control.hardware.hardware_info import hw_detector
from src.control.hardware.env_diagnoser import EnvDiagnoser
from src.core.engine.model_manager import ModelManager, MIRROR_DICT as MODEL_MIRRORS
from src.core.engine.engine_downloader import ENGINE_MODELS

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

logger = logging.getLogger(__name__)

# 日志目录单一来源：src.base.paths（= data/log）。
# 原来用 <gui 目录>/log —— 那目录从未存在，GUI 的「运行日志」页永远显示"日志文件不存在"。
try:
    from src.base.paths import LOG_APP_FILE, PROJECT_ROOT as _PROJECT_ROOT
except Exception:                     # 极端情况（paths 不可导入）下退回旧算法，只为不崩
    LOG_APP_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                'log', 'app.log')
    _PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

LOG_DIR = os.path.dirname(LOG_APP_FILE)
PROJECT_ROOT = _PROJECT_ROOT


THEMES = {
    "深海蓝": {
        "bg": "#0d1117", "card_bg": "#161b22", "text": "#f0f4ff",
        "text_secondary": "#8a98b5", "accent": "#4f9dff", "border": "#252a34",
        "input_bg": "#0d1117", "hover": "rgba(79,157,255,0.12)",
        "active": "rgba(79,157,255,0.18)", "success": "#2ed573",
        "warning": "#ffa502", "danger": "#ff4757",
    },
    "暗夜极客": {
        "bg": "#0a0e14", "card_bg": "#131720", "text": "#b3b8c8",
        "text_secondary": "#6a7394", "accent": "#00ffaa", "border": "#1e2433",
        "input_bg": "#0a0e14", "hover": "rgba(0,255,170,0.1)",
        "active": "rgba(0,255,170,0.18)", "success": "#00ffaa",
        "warning": "#ffaa00", "danger": "#ff4444",
    },
    "极简蓝光": {
        "bg": "#f0f4ff", "card_bg": "#ffffff", "text": "#1a2332",
        "text_secondary": "#6b7d9e", "accent": "#4f9dff", "border": "#e1e8f0",
        "input_bg": "#f0f4ff", "hover": "rgba(79,157,255,0.08)",
        "active": "rgba(79,157,255,0.15)", "success": "#2ed573",
        "warning": "#ffa502", "danger": "#ff4757",
    },
    "深邃漆黑": {
        "bg": "#000000", "card_bg": "#111111", "text": "#e0e0e0",
        "text_secondary": "#888888", "accent": "#ffffff", "border": "#222222",
        "input_bg": "#000000", "hover": "rgba(255,255,255,0.1)",
        "active": "rgba(255,255,255,0.15)", "success": "#4caf50",
        "warning": "#ff9800", "danger": "#f44336",
    },
    "琉璃青": {
        "bg": "#0f1a1a", "card_bg": "#162323", "text": "#d4eaea",
        "text_secondary": "#7aa3a3", "accent": "#00d4aa", "border": "#1e3030",
        "input_bg": "#0f1a1a", "hover": "rgba(0,212,170,0.12)",
        "active": "rgba(0,212,170,0.18)", "success": "#00d4aa",
        "warning": "#e8a838", "danger": "#e85a5a",
    },
}


class WorkerThread(QThread):
    finished = pyqtSignal(object)
    error = pyqtSignal(str)

    def __init__(self, target, args=None):
        super().__init__()
        self._target = target
        self._args = args or ()

    def run(self):
        try:
            result = self._target(*self._args)
            self.finished.emit(result)
        except Exception as e:
            self.error.emit(str(e))


class AdminGUI(QMainWindow):
    def __init__(self, cfg=None, web_base_url='http://127.0.0.1:5000'):
        super().__init__()
        self.cfg = cfg or ConfigManager()
        self.web_base_url = web_base_url
        self.server_config = self.cfg.get_server_config()
        self.user_mgr = UserManager()
        self.diagnoser = EnvDiagnoser()
        self.model_mgr = ModelManager()
        self.current_theme = '深海蓝'

        self.log_data_cache = []
        self.resource_timer = None
        self.diagnosis_result = None

        self._init_ui()

    def _apply_stylesheet(self):
        t = THEMES[self.current_theme]
        is_dark = self.current_theme != '极简蓝光'
        scrollbar = (
            'QScrollBar:vertical{width:6px;background:transparent;}'
            'QScrollBar::handle:vertical{background:%s;border-radius:3px;min-height:20px;}'
            'QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0px;}'
            'QScrollBar:horizontal{height:6px;background:transparent;}'
            'QScrollBar::handle:horizontal{background:%s;border-radius:3px;min-width:20px;}'
            'QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal{width:0px;}'
        ) % (t['text_secondary'], t['text_secondary'])

        self.setStyleSheet(f"""
            QMainWindow, QWidget#{self.objectName()} {{ background: {t['bg']}; color: {t['text']}; }}
            QTabWidget::pane {{ background: {t['bg']}; border: 1px solid {t['border']}; border-top: none; }}
            QTabBar::tab {{ background: {t['card_bg']}; color: {t['text_secondary']}; padding: 8px 16px;
                border: 1px solid {t['border']}; border-bottom: none; border-top-left-radius: 4px; border-top-right-radius: 4px;
                margin-right: 2px; font-size: 12px; min-width: 80px; }}
            QTabBar::tab:selected {{ background: {t['accent']}; color: #fff; font-weight: bold; }}
            QTabBar::tab:hover:!selected {{ background: {t['hover']}; color: {t['text']}; }}
            QPushButton {{ background: {t['card_bg']}; color: {t['text']}; border: 1px solid {t['border']};
                padding: 5px 14px; border-radius: 4px; font-size: 12px; min-height: 22px; }}
            QPushButton:hover {{ background: {t['hover']}; border-color: {t['accent']}; }}
            QPushButton:pressed {{ background: {t['active']}; }}
            QPushButton#btn-primary {{ background: {t['accent']}; color: #fff; border: none; font-weight: bold; }}
            QPushButton#btn-primary:hover {{ background: {t['accent']}cc; }}
            QPushButton#btn-danger {{ background: {t['danger']}; color: #fff; border: none; }}
            QPushButton#btn-danger:hover {{ background: {t['danger']}cc; }}
            QPushButton#btn-success {{ background: {t['success']}; color: #fff; border: none; }}
            QPushButton:disabled {{ background: {t['card_bg']}; color: {t['text_secondary']}; opacity: 0.5; }}
            QGroupBox {{ background: {t['card_bg']}; border: 1px solid {t['border']}; border-radius: 6px;
                margin-top: 14px; padding: 14px 12px 10px 12px; font-size: 12px; font-weight: bold; color: {t['text']}; }}
            QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; }}
            QLabel {{ color: {t['text']}; font-size: 12px; }}
            QLabel#label-secondary {{ color: {t['text_secondary']}; font-size: 11px; }}
            QLineEdit, QSpinBox, QDoubleSpinBox {{ background: {t['input_bg']}; color: {t['text']};
                border: 1px solid {t['border']}; border-radius: 4px; padding: 4px 8px; font-size: 12px;
                min-height: 20px; }}
            QLineEdit:focus, QSpinBox:focus {{ border-color: {t['accent']}; }}
            QComboBox {{ background: {t['input_bg']}; color: {t['text']}; border: 1px solid {t['border']};
                border-radius: 4px; padding: 4px 8px; font-size: 12px; min-height: 20px; }}
            QComboBox:hover {{ border-color: {t['accent']}; }}
            QComboBox::drop-down {{ border: none; width: 20px; }}
            QComboBox QAbstractItemView {{ background: {t['card_bg']}; color: {t['text']};
                selection-background-color: {t['accent']}; border: 1px solid {t['border']}; }}
            QCheckBox {{ color: {t['text']}; font-size: 12px; spacing: 6px; }}
            QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 3px;
                border: 1px solid {t['border']}; background: {t['input_bg']}; }}
            QCheckBox::indicator:checked {{ background: {t['accent']}; border-color: {t['accent']}; }}
            QProgressBar {{ background: {t['input_bg']}; border: 1px solid {t['border']};
                border-radius: 4px; text-align: center; font-size: 11px; color: {t['text']}; height: 18px; }}
            QProgressBar::chunk {{ background: {t['accent']}; border-radius: 3px; }}
            QTableWidget, QTreeWidget {{ background: {t['card_bg']}; color: {t['text']};
                border: 1px solid {t['border']}; border-radius: 4px; font-size: 12px; }}
            QTableWidget::item, QTreeWidget::item {{ padding: 4px 8px; border-bottom: 1px solid {t['border']}; }}
            QTableWidget::item:selected, QTreeWidget::item:selected {{ background: {t['accent']}; color: #fff; }}
            QHeaderView::section {{ background: {t['card_bg']}; color: {t['text_secondary']};
                border: none; border-bottom: 1px solid {t['border']}; padding: 6px 8px; font-weight: bold; font-size: 11px; }}
            QTextEdit {{ background: {t['input_bg']}; color: {t['text']}; border: 1px solid {t['border']};
                border-radius: 4px; padding: 6px; font-size: 12px; }}
            QSlider::groove:horizontal {{ height: 4px; background: {t['input_bg']}; border-radius: 2px; }}
            QSlider::handle:horizontal {{ background: {t['accent']}; width: 14px; height: 14px;
                margin: -5px 0; border-radius: 7px; }}
            QSlider::sub-page:horizontal {{ background: {t['accent']}; border-radius: 2px; }}
            QFrame#card {{ background: {t['card_bg']}; border: 1px solid {t['border']}; border-radius: 6px; padding: 10px; }}
            QFrame#stat-card {{ background: {t['card_bg']}; border: 1px solid {t['border']}; border-radius: 8px; padding: 8px; }}
            {scrollbar}
        """)

    def _card(self, title=None):
        f = QFrame()
        f.setObjectName('card')
        layout = QVBoxLayout(f)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        if title:
            label = QLabel(title)
            label.setStyleSheet(f'font-size:13px;font-weight:bold;color:{THEMES[self.current_theme]["text"]};')
            layout.addWidget(label)
        return f, layout

    def _row(self):
        w = QWidget()
        layout = QHBoxLayout(w)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        return w, layout

    def _init_ui(self):
        self.setWindowTitle('私有云管理控制台')
        self.setMinimumSize(1200, 780)
        self.setObjectName('MainWindow')
        self._apply_stylesheet()

        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        header = self._build_header()
        main_layout.addWidget(header)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self._build_all_tabs()
        main_layout.addWidget(self.tabs, 1)

        status = self._build_statusbar()
        main_layout.addWidget(status)

        self._start_resource_monitor()

    def _build_header(self):
        w = QWidget()
        w.setFixedHeight(48)
        t = THEMES[self.current_theme]
        w.setStyleSheet(f'background:{t["card_bg"]};border-bottom:1px solid {t["border"]};')
        layout = QHBoxLayout(w)
        layout.setContentsMargins(16, 0, 16, 0)

        title = QLabel('☁  私有云管理控制台')
        title.setStyleSheet(f'font-size:15px;font-weight:bold;color:{t["text"]};')
        layout.addWidget(title)

        layout.addStretch()

        self.theme_combo = QComboBox()
        self.theme_combo.addItems(list(THEMES.keys()))
        self.theme_combo.setCurrentText(self.current_theme)
        self.theme_combo.currentTextChanged.connect(self._on_theme_change)
        self.theme_combo.setFixedWidth(100)
        layout.addWidget(self.theme_combo)

        refresh_btn = QPushButton('⟳ 刷新配置')
        refresh_btn.clicked.connect(self._refresh_config)
        layout.addWidget(refresh_btn)

        return w

    def _build_statusbar(self):
        w = QWidget()
        w.setFixedHeight(28)
        t = THEMES[self.current_theme]
        w.setStyleSheet(f'background:{t["card_bg"]};border-top:1px solid {t["border"]};')
        layout = QHBoxLayout(w)
        layout.setContentsMargins(12, 0, 12, 0)

        self.status_label = QLabel('就绪')
        self.status_label.setStyleSheet(f'font-size:11px;color:{t["text_secondary"]};')
        layout.addWidget(self.status_label)

        layout.addStretch()

        self.hw_status = QLabel('检测硬件中...')
        self.hw_status.setStyleSheet(f'font-size:11px;color:{t["text_secondary"]};')
        layout.addWidget(self.hw_status)

        return w

    def _build_all_tabs(self):
        tabs_config = [
            ('📡 HLS服务', self._build_hls_tab),
            ('🎤 字幕生成', self._build_subtitle_tab),
            ('🧠 模型管理', self._build_model_tab),
            ('⬇ 下载源', self._build_download_tab),
            ('🔍 环境诊断', self._build_diagnosis_tab),
            ('📊 资源占用', self._build_resource_tab),
            ('👥 用户管理', self._build_user_tab),
            ('📋 访问日志', self._build_log_tab),
        ]
        self._tab_placeholder = {}
        for name, builder in tabs_config:
            placeholder = QWidget()
            placeholder._builder = builder
            placeholder._built = False
            idx = self.tabs.addTab(placeholder, name)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        QTimer.singleShot(50, lambda: self._build_tab_content(0))

    def _build_tab_content(self, index):
        if index < 0 or index >= self.tabs.count():
            return
        w = self.tabs.widget(index)
        if not w or getattr(w, '_built', False):
            return
        w._built = True
        builder = getattr(w, '_builder', None)
        if not builder:
            return
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(w)
        scroll.setFrameShape(QFrame.NoFrame)
        builder(w)
        self.tabs.removeTab(index)
        self.tabs.insertTab(index, scroll, self.tabs.tabText(index))

    def _on_tab_changed(self, index):
        QTimer.singleShot(50, lambda: self._build_tab_content(index))

    # ===================== 辅助方法 =====================

    def _save_server_config(self):
        self.cfg.save_server_config(self.server_config)

    def _refresh_config(self):
        self.server_config = self.cfg.get_server_config()
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            if w and w.widget():
                w = w.widget()
            if w and hasattr(w, 'refresh_ui'):
                w.refresh_ui()
        self.status_label.setText('配置已刷新')

    def _on_theme_change(self, name):
        self.current_theme = name
        self._apply_stylesheet()
        self.status_label.setText(f'主题切换至: {name}')

    def _start_resource_monitor(self):
        try:
            info = hw_detector.get_static_info()
            gpu_name = info.gpu.name if info.gpu and info.gpu.available else '无GPU'
            cpu = info.cpu.logical_cores
            mem = info.memory.total_gb
            self.hw_status.setText(f'CPU: {cpu}核 | GPU: {gpu_name} | 内存: {mem:.0f}GB')
        except Exception:
            logger.debug('获取硬件静态信息失败，使用默认状态')
            self.hw_status.setText('硬件信息加载完成')

        if HAS_PSUTIL:
            self.resource_timer = QTimer()
            self.resource_timer.timeout.connect(self._update_resource_stats)
            self.resource_timer.start(3000)

    def _update_resource_stats(self):
        if not HAS_PSUTIL:
            return
        try:
            cpu_pct = psutil.cpu_percent(interval=0)
            mem = psutil.virtual_memory()
            self.hw_status.setText(f'CPU: {cpu_pct:.0f}% | 内存: {mem.percent:.0f}% ({mem.used/1024**3:.1f}GB/{mem.total/1024**3:.1f}GB)')
        except Exception:
            logger.debug('更新资源统计信息失败')
            pass

    def make_cfg_row(self, label, widget):
        w = QWidget()
        layout = QHBoxLayout(w)
        layout.setContentsMargins(0, 2, 0, 2)
        l = QLabel(label)
        l.setFixedWidth(130)
        layout.addWidget(l)
        layout.addWidget(widget, 1)
        return w

    def add_separator(self, layout):
        t = THEMES[self.current_theme]
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet(f'border:none;border-top:1px solid {t["border"]};margin:4px 0;')
        layout.addWidget(line)

    def _get_bool_cfg(self, key, default=False):
        v = self.server_config.get(key, default)
        if isinstance(v, bool):
            return v
        return str(v).lower() in ('true', '1', 'yes') if v else default

    def _set_cfg(self, key, value):
        self.server_config[key] = value

    # ==================== Tab 1: HLS 服务 ====================

    def _build_hls_tab(self, parent):
        t = THEMES[self.current_theme]
        layout = QVBoxLayout(parent)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        # 基础设置
        card1, c1 = self._card('HLS 基础设置')

        self.hls_enabled = QCheckBox('启用 HLS 转码')
        self.hls_enabled.setChecked(self._get_bool_cfg('hls_enabled', True))
        self.hls_enabled.toggled.connect(lambda v: self._set_cfg('hls_enabled', v))
        c1.addWidget(self.hls_enabled)

        self.hls_gpu = QCheckBox('启用 GPU 硬件加速')
        self.hls_gpu.setChecked(self._get_bool_cfg('hls_gpu', True))
        self.hls_gpu.toggled.connect(lambda v: self._set_cfg('hls_gpu', v))
        c1.addWidget(self.hls_gpu)

        self.hls_real_time = QCheckBox('实时转码模式（按需转码，节省空间）')
        self.hls_real_time.setChecked(self._get_bool_cfg('hls_real_time_enabled', True))
        self.hls_real_time.toggled.connect(lambda v: self._set_cfg('hls_real_time_enabled', v))
        c1.addWidget(self.hls_real_time)

        self.hls_auto = QCheckBox('自动转码（监控目录变化自动转码）')
        self.hls_auto.setChecked(self._get_bool_cfg('hls_auto_enabled', False))
        self.hls_auto.toggled.connect(lambda v: self._set_cfg('hls_auto_enabled', v))
        c1.addWidget(self.hls_auto)

        r1w, r1l = self._row()
        self.hls_seg_time = QSpinBox()
        self.hls_seg_time.setRange(2, 60)
        self.hls_seg_time.setValue(self.server_config.get('hls_time', 10))
        self.hls_seg_time.valueChanged.connect(lambda v: self._set_cfg('hls_time', v))
        r1l.addWidget(self.make_cfg_row('分片时长 (秒):', self.hls_seg_time))
        self.hls_cache_max = QSpinBox()
        self.hls_cache_max.setRange(1, 200)
        self.hls_cache_max.setSuffix(' GB')
        self.hls_cache_max.setValue(self.server_config.get('hls_max_cache_size_gb', 30))
        self.hls_cache_max.valueChanged.connect(lambda v: self._set_cfg('hls_max_cache_size_gb', v))
        r1l.addWidget(self.make_cfg_row('缓存上限:', self.hls_cache_max))
        layout.addWidget(card1)
        layout.addWidget(r1w)

        # 画质设置
        card2, c2 = self._card('画质预设')
        qualities = self.server_config.get('hls_qualities', ['720p', '1080p', 'original'])
        self.quality_checks = {}
        for q in ['480p', '720p', '1080p', 'original']:
            cb = QCheckBox(q)
            cb.setChecked(q in qualities)
            cb.toggled.connect(self._on_quality_change)
            c2.addWidget(cb)
            self.quality_checks[q] = cb
        layout.addWidget(card2)

        # GPU 显存限制
        card3, c3 = self._card('GPU 限制')
        self.gpu_mem = QSpinBox()
        self.gpu_mem.setRange(256, 24000)
        self.gpu_mem.setSingleStep(256)
        self.gpu_mem.setSuffix(' MB')
        self.gpu_mem.setValue(self.server_config.get('hls_gpu_memory_mb', 2048))
        self.gpu_mem.valueChanged.connect(lambda v: self._set_cfg('hls_gpu_memory_mb', v))
        c3.addWidget(self.make_cfg_row('GPU 显存上限:', self.gpu_mem))
        self.add_separator(c3)

        save_btn = QPushButton('💾 保存 HLS 设置')
        save_btn.setObjectName('btn-primary')
        save_btn.clicked.connect(self._save_hls_config)
        c3.addWidget(save_btn)
        layout.addWidget(card3)

        layout.addStretch()

    def _on_quality_change(self):
        checked = [name for name, cb in self.quality_checks.items() if cb.isChecked()]
        if not checked:
            checked = ['720p']
            self.quality_checks['720p'].setChecked(True)
        self._set_cfg('hls_qualities', checked)

    def _save_hls_config(self):
        self._set_cfg('hls_enabled', self.hls_enabled.isChecked())
        self._set_cfg('hls_gpu', self.hls_gpu.isChecked())
        self._set_cfg('hls_real_time_enabled', self.hls_real_time.isChecked())
        self._set_cfg('hls_auto_enabled', self.hls_auto.isChecked())
        self._save_server_config()
        self.status_label.setText('✅ HLS 设置已保存')

    # ==================== Tab 2: 字幕生成 ====================

    def _build_subtitle_tab(self, parent):
        layout = QVBoxLayout(parent)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        card1, c1 = self._card('字幕引擎设置')

        self.sub_enabled = QCheckBox('启用字幕生成')
        self.sub_enabled.setChecked(self._get_bool_cfg('subtitle_enabled', True))
        self.sub_enabled.toggled.connect(lambda v: self._set_cfg('subtitle_enabled', v))
        c1.addWidget(self.sub_enabled)

        r1w, r1l = self._row()
        self.engine_combo = QComboBox()
        engines = ['faster-whisper', 'openai-whisper', 'SenseVoice', 'Fun-ASR-Nano', 'Paraformer']
        self.engine_combo.addItems(engines)
        self.engine_combo.setCurrentText(self.server_config.get('subtitle_engine', 'faster-whisper'))
        self.engine_combo.currentTextChanged.connect(lambda v: self._set_cfg('subtitle_engine', v))
        self.engine_combo.currentTextChanged.connect(self._refresh_sub_model_combo)
        r1l.addWidget(self.make_cfg_row('语音引擎:', self.engine_combo))

        self.model_combo = QComboBox()
        self.model_combo.currentTextChanged.connect(
            lambda: self._set_cfg('subtitle_model', self.model_combo.currentData() or self.model_combo.currentText()))
        r1l.addWidget(self.make_cfg_row('模型大小:', self.model_combo))
        self._refresh_sub_model_combo()  # 按当前引擎初始化模型下拉
        layout.addWidget(card1)
        layout.addWidget(r1w)

        card2, c2 = self._card('运行与输出')

        r2w, r2l = self._row()
        self.device_combo = QComboBox()
        self.device_combo.addItems(['auto', 'cpu', 'cuda'])
        self.device_combo.setCurrentText(self.server_config.get('subtitle_device', 'auto'))
        self.device_combo.currentTextChanged.connect(lambda v: self._set_cfg('subtitle_device', v))
        r2l.addWidget(self.make_cfg_row('运行设备:', self.device_combo))

        self.format_combo = QComboBox()
        self.format_combo.addItems(['vtt', 'srt'])
        self.format_combo.setCurrentText(self.server_config.get('subtitle_format', 'vtt'))
        self.format_combo.currentTextChanged.connect(lambda v: self._set_cfg('subtitle_format', v))
        r2l.addWidget(self.make_cfg_row('字幕格式:', self.format_combo))
        layout.addWidget(card2)
        layout.addWidget(r2w)

        card2b, c2b = self._card('字幕同步与说话人')

        self.diarization_cb = QCheckBox('启用说话人分离')
        self.diarization_cb.setChecked(self._get_bool_cfg('diarization_enabled', False))
        self.diarization_cb.toggled.connect(lambda v: self._set_cfg('diarization_enabled', v))
        c2b.addWidget(self.diarization_cb)

        r2bw, r2bl = self._row()
        from PyQt5.QtWidgets import QSpinBox
        self.offset_spin = QSpinBox()
        self.offset_spin.setRange(-10000, 10000)
        self.offset_spin.setSuffix(' ms')
        self.offset_spin.setValue(self.server_config.get('subtitle_time_offset_ms', 0))
        self.offset_spin.valueChanged.connect(lambda v: self._set_cfg('subtitle_time_offset_ms', v))
        r2bl.addWidget(self.make_cfg_row('字幕时间偏移:', self.offset_spin))
        layout.addWidget(card2b)
        layout.addWidget(r2bw)

        card3, c3 = self._card('翻译设置')

        self.auto_translate = QCheckBox('自动翻译字幕')
        self.auto_translate.setChecked(self._get_bool_cfg('subtitle_auto_translate', True))
        self.auto_translate.toggled.connect(lambda v: self._set_cfg('subtitle_auto_translate', v))
        c3.addWidget(self.auto_translate)

        r3w, r3l = self._row()
        self.trans_mode = QComboBox()
        self.trans_mode.addItems(['local', 'ai'])
        self.trans_mode.setCurrentText(self.server_config.get('translate_mode', 'local'))
        self.trans_mode.currentTextChanged.connect(lambda v: self._set_cfg('translate_mode', v))
        r3l.addWidget(self.make_cfg_row('翻译模式:', self.trans_mode))

        self.trans_target = QComboBox()
        self.trans_target.addItems(['zh', 'en', 'ja', 'ko'])
        self.trans_target.setCurrentText(self.server_config.get('translate_target', 'zh'))
        self.trans_target.currentTextChanged.connect(lambda v: self._set_cfg('translate_target', v))
        r3l.addWidget(self.make_cfg_row('目标语言:', self.trans_target))
        layout.addWidget(card3)
        layout.addWidget(r3w)

        card4, c4 = self._card('自动字幕')
        self.auto_sub = QCheckBox('启用自动字幕（监控目录自动生成）')
        self.auto_sub.setChecked(self._get_bool_cfg('auto_subtitle_enabled', False))
        self.auto_sub.toggled.connect(lambda v: self._set_cfg('auto_subtitle_enabled', v))
        c4.addWidget(self.auto_sub)

        r4w, r4l = self._row()
        self.sub_out_dir = QLineEdit(self.server_config.get('subtitle_output_dir', 'huanchun/subtitles'))
        self.sub_out_dir.textChanged.connect(lambda v: self._set_cfg('subtitle_output_dir', v))
        r4l.addWidget(self.make_cfg_row('输出目录:', self.sub_out_dir))
        layout.addWidget(card4)
        layout.addWidget(r4w)

        save_btn = QPushButton('💾 保存字幕设置')
        save_btn.setObjectName('btn-primary')
        save_btn.clicked.connect(self._save_subtitle_config)
        layout.addWidget(save_btn)

        layout.addStretch()

    def _refresh_sub_model_combo(self):
        """根据所选引擎动态刷新模型下拉，并标注已下载状态（引擎↔模型自适应匹配）。

        Fun-ASR-Nano 仅 Fun-ASR-Nano-2512、SenseVoice 仅 SenseVoice、Paraformer 仅
        paraformer-zh，与 whisper 的 tiny~large-v3 不同，必须随引擎联动，避免保存无效组合。
        """
        if not hasattr(self, 'model_combo') or not hasattr(self, 'engine_combo'):
            return
        eng = self.engine_combo.currentText()
        info = ENGINE_MODELS.get(eng, {})
        models = list((info.get('models') or {}).keys())
        if not models:
            models = ['tiny', 'base', 'small', 'medium', 'large', 'large-v3']
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        try:
            mm = ModelManager()
            for m in models:
                label = m + (' ✓' if mm.is_model_downloaded(eng, m) else '')
                self.model_combo.addItem(label, m)
        except Exception:
            for m in models:
                self.model_combo.addItem(m, m)
        cur = self.server_config.get('subtitle_model', 'small')
        idx = self.model_combo.findData(cur)
        if idx >= 0:
            self.model_combo.setCurrentIndex(idx)
        else:
            self.model_combo.setCurrentText(cur)
        self.model_combo.blockSignals(False)

    def _save_subtitle_config(self):
        self._save_server_config()
        self.status_label.setText('✅ 字幕设置已保存')

    # ==================== Tab 3: 模型管理 ====================

    def _build_model_tab(self, parent):
        layout = QVBoxLayout(parent)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        card1, c1 = self._card('模型下载管理')

        info_label = QLabel('选择模型引擎和大小，点击下载。下载源可在「下载源」标签页配置。')
        info_label.setObjectName('label-secondary')
        info_label.setWordWrap(True)
        c1.addWidget(info_label)

        r1w, r1l = self._row()
        self.dl_engine = QComboBox()
        self.dl_engine.addItems(list(ENGINE_MODELS.keys()))
        self.dl_engine.currentTextChanged.connect(self._on_model_engine_change)
        r1l.addWidget(self.make_cfg_row('引擎:', self.dl_engine))

        self.dl_size = QComboBox()
        self._update_model_sizes()
        r1l.addWidget(self.make_cfg_row('模型大小:', self.dl_size))
        layout.addWidget(card1)
        layout.addWidget(r1w)

        self.model_info = QTextEdit()
        self.model_info.setReadOnly(True)
        self.model_info.setMaximumHeight(80)
        self._update_model_info()
        layout.addWidget(self.model_info)

        self.dl_progress = QProgressBar()
        self.dl_progress.setVisible(False)
        layout.addWidget(self.dl_progress)

        r2w, r2l = self._row()
        dl_btn = QPushButton('⬇ 下载模型')
        dl_btn.setObjectName('btn-primary')
        dl_btn.clicked.connect(self._download_model)
        r2l.addWidget(dl_btn)

        check_btn = QPushButton('⟳ 检查已安装')
        check_btn.clicked.connect(self._check_installed_models)
        r2l.addWidget(check_btn)

        refresh_btn = QPushButton('⟳ 刷新列表')
        refresh_btn.clicked.connect(self._refresh_model_list)
        r2l.addWidget(refresh_btn)
        layout.addWidget(r2w)

        card2, c2 = self._card('已安装模型列表')
        self.model_tree = QTreeWidget()
        self.model_tree.setHeaderLabels(['引擎', '模型', '状态', '路径'])
        self.model_tree.setAlternatingRowColors(False)
        self.model_tree.setRootIsDecorated(False)
        c2.addWidget(self.model_tree)
        layout.addWidget(card2)

        layout.addStretch()

    def _on_model_engine_change(self):
        self._update_model_sizes()
        self._update_model_info()

    def _update_model_sizes(self):
        eng = self.dl_engine.currentText()
        models = ENGINE_MODELS.get(eng, {}).get('models', {})
        self.dl_size.clear()
        self.dl_size.addItems(list(models.keys()))

    def _update_model_info(self):
        eng = self.dl_engine.currentText()
        size = self.dl_size.currentText()
        info = ENGINE_MODELS.get(eng, {}).get('models', {}).get(size, {})
        desc = ENGINE_MODELS.get(eng, {}).get('desc', '')
        if info:
            txt = f'📦 大小: {info.get("size", "?")}  |  ⚡ 速度: {info.get("speed", "?")}  |  ⭐ 精度: {info.get("accuracy", "?")}\n{desc}'
        else:
            txt = desc
        self.model_info.setText(txt)

    def _download_model(self):
        eng = self.dl_engine.currentText()
        size = self.dl_size.currentText()
        mirror = self.server_config.get('hf_mirror', 'auto')

        self.dl_progress.setVisible(True)
        self.dl_progress.setValue(0)
        self.status_label.setText(f'⬇ 下载 {eng}/{size}...')

        def task():
            self.model_mgr.download_model(eng, size, mirror=mirror, progress_callback=lambda p: None)
            return True

        thread = WorkerThread(task)
        thread.finished.connect(lambda r: self._on_dl_finished(eng, size))
        thread.error.connect(lambda e: self._on_dl_error(e))
        thread.start()

    def _on_dl_finished(self, eng, size):
        self.dl_progress.setVisible(False)
        self.dl_progress.setValue(100)
        self.status_label.setText(f'✅ {eng}/{size} 下载完成')
        self._check_installed_models()

    def _on_dl_error(self, err):
        self.dl_progress.setVisible(False)
        self.status_label.setText(f'❌ 下载失败: {err}')

    def _check_installed_models(self):
        self.model_tree.clear()
        installed = self.model_mgr.list_installed_models() if hasattr(self.model_mgr, 'list_installed_models') else {}
        if not installed:
            item = QTreeWidgetItem(['', '', '暂无已安装模型', ''])
            self.model_tree.addTopLevelItem(item)
            return
        for eng, models in installed.items():
            for size, path in models.items():
                item = QTreeWidgetItem([eng, size, '已安装', path])
                self.model_tree.addTopLevelItem(item)

    def _refresh_model_list(self):
        self._check_installed_models()
        self.status_label.setText('模型列表已刷新')

    # ==================== Tab 4: 下载源 ====================

    def _build_download_tab(self, parent):
        layout = QVBoxLayout(parent)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        card1, c1 = self._card('HuggingFace 镜像源')
        self.hf_mirror = QComboBox()
        mirrors = list(MODEL_MIRRORS.keys()) if MODEL_MIRRORS else ['auto']
        self.hf_mirror.addItems(mirrors)
        current = self.server_config.get('hf_mirror', 'auto')
        if current not in mirrors:
            current = 'auto'
        self.hf_mirror.setCurrentText(current)
        self.hf_mirror.currentTextChanged.connect(lambda v: self._set_cfg('hf_mirror', v))
        c1.addWidget(self.make_cfg_row('HF 镜像:', self.hf_mirror))

        self.hf_token = QLineEdit(self.server_config.get('hf_token', ''))
        self.hf_token.setEchoMode(QLineEdit.Password)
        self.hf_token.textChanged.connect(lambda v: self._set_cfg('hf_token', v))
        c1.addWidget(self.make_cfg_row('HF Token:', self.hf_token))
        layout.addWidget(card1)

        card2, c2 = self._card('网络与代理')
        self.proxy = QLineEdit(self.server_config.get('proxy', ''))
        self.proxy.setPlaceholderText('例如: http://127.0.0.1:7890')
        self.proxy.textChanged.connect(lambda v: self._set_cfg('proxy', v))
        c2.addWidget(self.make_cfg_row('代理地址:', self.proxy))
        layout.addWidget(card2)

        card3, c3 = self._card('下载限速')
        self.dl_speed = QSpinBox()
        self.dl_speed.setRange(0, 100000)
        self.dl_speed.setSuffix(' KB/s')
        self.dl_speed.setSpecialValueText('不限速')
        self.dl_speed.setValue(self.server_config.get('download_speed_limit_kb', 0))
        self.dl_speed.valueChanged.connect(lambda v: self._set_cfg('download_speed_limit_kb', v))
        c3.addWidget(self.make_cfg_row('下载限速:', self.dl_speed))
        layout.addWidget(card3)

        save_btn = QPushButton('💾 保存下载源设置')
        save_btn.setObjectName('btn-primary')
        save_btn.clicked.connect(self._save_download_config)
        layout.addWidget(save_btn)
        layout.addStretch()

    def _save_download_config(self):
        self._save_server_config()
        self.status_label.setText('✅ 下载源设置已保存')

    # ==================== Tab 5: 环境诊断 ====================

    def _build_diagnosis_tab(self, parent):
        layout = QVBoxLayout(parent)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        toolbar = QHBoxLayout()
        run_btn = QPushButton('🔍 运行全面诊断')
        run_btn.setObjectName('btn-primary')
        run_btn.clicked.connect(self._run_diagnosis)
        toolbar.addWidget(run_btn)

        refresh_btn = QPushButton('⟳ 刷新')
        refresh_btn.clicked.connect(lambda: self._run_diagnosis(refresh=True))
        toolbar.addWidget(refresh_btn)
        toolbar.addStretch()
        layout.addLayout(toolbar)

        card, self.diag_layout = self._card('诊断结果')
        self.diag_text = QTextEdit()
        self.diag_text.setReadOnly(True)
        self.diag_text.setMinimumHeight(300)
        self.diag_layout.addWidget(self.diag_text)
        layout.addWidget(card, 1)

    def _run_diagnosis(self, refresh=False):
        self.diag_text.setText('正在诊断中...\n')
        self.status_label.setText('🔍 运行环境诊断...')

        def task():
            return self.diagnoser.run_diagnosis(refresh=refresh)

        thread = WorkerThread(task)
        thread.finished.connect(self._on_diagnosis_done)
        thread.error.connect(lambda e: self.diag_text.setText(f'诊断失败: {e}'))
        thread.start()

    def _on_diagnosis_done(self, result):
        if not result:
            self.diag_text.setText('诊断结果为空')
            return

        lines = []
        t = THEMES[self.current_theme]

        # 系统信息
        sys_info = result.get('system', {})
        lines.append('═══ 系统信息 ═══')
        lines.append(f'  操作系统: {sys_info.get("os", "?")}  {sys_info.get("os_version", "")}')
        lines.append(f'  Python: {sys_info.get("python_version", "?")}')
        lines.append(f'  CPU: {sys_info.get("cpu", {}).get("brand", "?")} ({sys_info.get("cpu", {}).get("cores", "?")}核)')
        lines.append(f'  内存: {sys_info.get("memory", {}).get("total_gb", "?")}GB')
        lines.append('')

        # GPU
        gpu = result.get('gpu', {})
        lines.append('═══ GPU 信息 ═══')
        if gpu.get('available'):
            lines.append(f'  ✅ {gpu.get("name", "GPU")}')
            lines.append(f'  显存: {gpu.get("memory", {}).get("total_gb", "?")}GB')
            lines.append(f'  CUDA: {"✅" if gpu.get("cuda_available") else "❌"}')
            if gpu.get('cuda_version'):
                lines.append(f'  CUDA 版本: {gpu["cuda_version"]}')
            lines.append(f'  cuDNN: {"✅" if gpu.get("cudnn_available") else "❌"}')
        else:
            lines.append('  ❌ 未检测到 NVIDIA GPU')
        lines.append('')

        # Python包
        pkgs = result.get('python_packages', {})
        lines.append('═══ Python 包 ═══')
        required_ok = required_missing = 0
        for name, info in pkgs.items():
            if info.get('critical'):
                if info.get('installed'):
                    lines.append(f'  ✅ {info.get("label", name)} {info.get("version", "")}')
                    required_ok += 1
                else:
                    lines.append(f'  ❌ {info.get("label", name)} — 未安装')
                    required_missing += 1
        if required_missing == 0:
            lines.append(f'  所有核心依赖 ({required_ok}/{required_ok}) 已就绪 ✅')
        lines.append('')
        lines.append('--- 可选包 ---')
        for name, info in pkgs.items():
            if not info.get('critical'):
                if info.get('installed'):
                    lines.append(f'  ✅ {info.get("label", name)} {info.get("version", "")}')
                else:
                    lines.append(f'  ⭕ {info.get("label", name)} — {info.get("note", "未安装")}')
        lines.append('')

        # 二进制文件
        bins = result.get('binary_files', {})
        lines.append('═══ 二进制工具 ═══')
        for name, info in bins.items():
            lines.append(f'  {"✅" if info.get("found") else "❌"} {info.get("label", name)}: {info.get("path", "未找到")}')
        lines.append('')

        # 模型文件
        models = result.get('model_files', {})
        lines.append('═══ 模型文件 ═══')
        found_models = False
        for name, info in models.items():
            if info.get('found'):
                lines.append(f'  ✅ {info.get("label", name)} ({info.get("size_mb", "?")}MB)')
                found_models = True
        if not found_models:
            lines.append('  📭 尚未下载任何模型，请前往「模型管理」标签页下载')
        lines.append('')

        # 综合评分
        overall = result.get('overall', {})
        score = overall.get('score', 0)
        status_text = overall.get('status', 'unknown')
        lines.append('═══ 综合评估 ═══')
        if status_text == 'excellent':
            lines.append(f'  🏆 评分: {score}/100 — 运行环境极佳')
        elif status_text == 'good':
            lines.append(f'  ✅ 评分: {score}/100 — 运行环境良好')
        elif status_text == 'fair':
            lines.append(f'  ⚠ 评分: {score}/100 — 部分组件缺失，可能影响功能')
        else:
            lines.append(f'  ❌ 评分: {score}/100 — 环境不完整，请查看上方详情')

        self.diag_text.setText('\n'.join(lines))
        self.diagnosis_result = result
        self.status_label.setText(f'✅ 诊断完成 — 评分: {score}/100')

    # ==================== Tab 6: 资源占用 ====================

    def _build_resource_tab(self, parent):
        layout = QVBoxLayout(parent)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        if not HAS_PSUTIL:
            layout.addWidget(QLabel('⚠ psutil 未安装，无法显示实时资源占用'))
            layout.addWidget(QLabel('请执行: pip install psutil'))
            return

        card1, self.res_cpu_layout = self._card('CPU 占用')
        self.cpu_bar = QProgressBar()
        self.cpu_bar.setRange(0, 100)
        self.cpu_bar.setTextVisible(True)
        self.cpu_label = QLabel('等待数据...')
        self.res_cpu_layout.addWidget(self.cpu_bar)
        self.res_cpu_layout.addWidget(self.cpu_label)
        layout.addWidget(card1)

        card2, self.res_mem_layout = self._card('内存占用')
        self.mem_bar = QProgressBar()
        self.mem_bar.setRange(0, 100)
        self.mem_bar.setTextVisible(True)
        self.mem_label = QLabel('等待数据...')
        self.res_mem_layout.addWidget(self.mem_bar)
        self.res_mem_layout.addWidget(self.mem_label)
        layout.addWidget(card2)

        card3, self.res_gpu_layout = self._card('GPU 信息')
        self.gpu_info_label = QLabel('检测中...')
        self.gpu_info_label.setWordWrap(True)
        self.res_gpu_layout.addWidget(self.gpu_info_label)
        layout.addWidget(card3)

        card4, self.res_disk_layout = self._card('磁盘占用')
        self.disk_bar = QProgressBar()
        self.disk_bar.setRange(0, 100)
        self.disk_bar.setTextVisible(True)
        self.disk_label = QLabel('等待数据...')
        self.res_disk_layout.addWidget(self.disk_bar)
        self.res_disk_layout.addWidget(self.disk_label)
        layout.addWidget(card4)

        if self.resource_timer:
            self.resource_timer.timeout.connect(self._update_resource_tab)
            self.resource_timer.start(2000)

    def _update_resource_tab(self):
        if not HAS_PSUTIL:
            return
        try:
            cpu_pct = psutil.cpu_percent(interval=0)
            self.cpu_bar.setValue(int(cpu_pct))
            cpu_count = psutil.cpu_count()
            self.cpu_label.setText(f'总使用率: {cpu_pct:.1f}% | 逻辑核心: {cpu_count}')

            mem = psutil.virtual_memory()
            self.mem_bar.setValue(int(mem.percent))
            used_gb = mem.used / 1024**3
            total_gb = mem.total / 1024**3
            self.mem_label.setText(f'已用: {used_gb:.1f}GB / 共 {total_gb:.1f}GB ({mem.percent:.1f}%)')

            disk = psutil.disk_usage(PROJECT_ROOT)
            self.disk_bar.setValue(int(disk.percent))
            disk_used = disk.used / 1024**3
            disk_total = disk.total / 1024**3
            self.disk_label.setText(f'已用: {disk_used:.1f}GB / 共 {disk_total:.1f}GB ({disk.percent:.1f}%)')

            try:
                info = hw_detector.get_static_info()
                if info.gpu and info.gpu.available:
                    gpu_lines = [f'✅ {info.gpu.name}', f'显存: {info.gpu.memory_gb:.0f}GB']
                    if info.gpu.nvenc:
                        gpu_lines.append('NVENC 编码: ✅')
                    if info.gpu.nvdec:
                        gpu_lines.append('NVDEC 解码: ✅')
                    self.gpu_info_label.setText(' | '.join(gpu_lines))
                else:
                    self.gpu_info_label.setText('❌ 未检测到可用 GPU')
            except Exception:
                logger.debug('获取 GPU 信息失败')
                self.gpu_info_label.setText('GPU 信息不可用')
        except Exception:
            logger.debug('更新资源标签页失败')
            pass

    # ==================== Tab 7: 用户管理 ====================

    def _build_user_tab(self, parent):
        layout = QVBoxLayout(parent)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        toolbar = QHBoxLayout()
        add_btn = QPushButton('➕ 添加用户')
        add_btn.setObjectName('btn-primary')
        add_btn.clicked.connect(self._add_user_dialog)
        toolbar.addWidget(add_btn)

        del_btn = QPushButton('🗑 删除用户')
        del_btn.setObjectName('btn-danger')
        del_btn.clicked.connect(self._delete_user)
        toolbar.addWidget(del_btn)

        refresh_btn = QPushButton('⟳ 刷新')
        refresh_btn.clicked.connect(self._refresh_user_list)
        toolbar.addWidget(refresh_btn)
        toolbar.addStretch()
        layout.addLayout(toolbar)

        self.user_tree = QTreeWidget()
        self.user_tree.setHeaderLabels(['用户名', '角色', '上传', '下载', '视频', '图库', '修改', '访问路径'])
        self.user_tree.setRootIsDecorated(False)
        self.user_tree.setAlternatingRowColors(False)
        self.user_tree.itemDoubleClicked.connect(self._edit_user_dialog)
        layout.addWidget(self.user_tree, 1)

        self._refresh_user_list()

    def _refresh_user_list(self):
        self.user_tree.clear()
        users = self.cfg.get_users()
        if not users:
            item = QTreeWidgetItem(['', '', '', '', '', '', '', '暂无用户'])
            self.user_tree.addTopLevelItem(item)
            return
        for uname, info in users.items():
            perms = info.get('permissions', {})
            paths = info.get('allowed_paths', [])
            item = QTreeWidgetItem([
                uname,
                info.get('role', 'user'),
                '✅' if perms.get('upload') else '❌',
                '✅' if perms.get('download') else '❌',
                '✅' if perms.get('video') else '❌',
                '✅' if perms.get('gallery') else '❌',
                '✅' if perms.get('modify') else '❌',
                ', '.join(paths[:2]) + ('...' if len(paths) > 2 else '') if paths else '/'
            ])
            self.user_tree.addTopLevelItem(item)
        for i in range(7):
            self.user_tree.resizeColumnToContents(i)

    def _add_user_dialog(self):
        dialog = UserEditDialog(self, '', {}, [], 'add', self.current_theme)
        if dialog.exec_() == QDialog.Accepted:
            data = dialog.get_data()
            username = data['username']
            password = data['password']
            if not username or not password:
                QMessageBox.warning(self, '错误', '用户名和密码不能为空')
                return
            try:
                self.user_mgr.add_user(username, password, data['permissions'], data['paths'])
                self._refresh_user_list()
                self.status_label.setText(f'✅ 用户 {username} 已添加')
            except Exception as e:
                QMessageBox.critical(self, '错误', str(e))

    def _edit_user_dialog(self, item, col):
        username = item.text(0)
        if not username or username == '暂无用户':
            return
        users = self.cfg.get_users()
        info = users.get(username, {})
        perms = info.get('permissions', {})
        paths = info.get('allowed_paths', [])
        dialog = UserEditDialog(self, username, perms, paths, 'edit', self.current_theme)
        if dialog.exec_() == QDialog.Accepted:
            data = dialog.get_data()
            try:
                self.user_mgr.update_user(username, permissions=data['permissions'], allowed_paths=data['paths'])
                self._refresh_user_list()
                self.status_label.setText(f'✅ 用户 {username} 已更新')
            except Exception as e:
                QMessageBox.critical(self, '错误', str(e))

    def _delete_user(self):
        item = self.user_tree.currentItem()
        if not item:
            QMessageBox.information(self, '提示', '请先选择一个用户')
            return
        username = item.text(0)
        if not username or username == '暂无用户':
            return
        if username == 'admin':
            QMessageBox.warning(self, '错误', '不能删除管理员账号')
            return
        reply = QMessageBox.question(self, '确认删除', f'确定删除用户 "{username}"？',
                                      QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.Yes:
            try:
                self.user_mgr.delete_user(username)
                self._refresh_user_list()
                self.status_label.setText(f'✅ 用户 {username} 已删除')
            except Exception as e:
                QMessageBox.critical(self, '错误', str(e))

    # ==================== Tab 8: 访问日志 ====================

    def _build_log_tab(self, parent):
        layout = QVBoxLayout(parent)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        toolbar = QHBoxLayout()
        load_btn = QPushButton('📂 加载日志')
        load_btn.setObjectName('btn-primary')
        load_btn.clicked.connect(self._load_logs)
        toolbar.addWidget(load_btn)

        export_btn = QPushButton('📤 导出 CSV')
        export_btn.clicked.connect(self._export_logs)
        toolbar.addWidget(export_btn)

        clear_btn = QPushButton('🗑 清空显示')
        clear_btn.clicked.connect(lambda: self.log_table.setRowCount(0))
        toolbar.addWidget(clear_btn)

        toolbar.addStretch()

        self.log_filter = QLineEdit()
        self.log_filter.setPlaceholderText('🔍 过滤关键词...')
        self.log_filter.textChanged.connect(self._filter_logs)
        self.log_filter.setFixedWidth(200)
        toolbar.addWidget(self.log_filter)

        layout.addLayout(toolbar)

        self.log_table = QTableWidget()
        self.log_table.setColumnCount(6)
        self.log_table.setHorizontalHeaderLabels(['时间', '用户', 'IP', '方法', '路径', '状态码'])
        self.log_table.setAlternatingRowColors(False)
        self.log_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.log_table.horizontalHeader().setStretchLastSection(True)
        self.log_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        layout.addWidget(self.log_table, 1)

        self.log_count_label = QLabel('未加载日志')
        self.log_count_label.setObjectName('label-secondary')
        layout.addWidget(self.log_count_label)

    def _load_logs(self):
        log_path = LOG_APP_FILE
        if not os.path.exists(log_path):
            self.log_count_label.setText('日志文件不存在')
            return

        self.status_label.setText('📂 加载日志中...')

        def task():
            entries = []
            pattern = re.compile(
                r'(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2},\d{3})\s+\[INFO\]\s+web_main:\s+📨?\s*'
                r'\[(.*?)\]\s+(\w+)\s+(/\S*)'
            )
            resp_pattern = re.compile(
                r'(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2},\d{3})\s+\[INFO\]\s+web_main:\s+📩?\s*'
                r'\[(.*?)\]\s+(\w+)\s+(/\S*)\s+→\s+(\d+)'
            )

            with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
                for line in f:
                    m = resp_pattern.search(line)
                    if m:
                        ts, user, method, path, status = m.groups()
                        entries.append({
                            'time': ts, 'user': user.strip(),
                            'ip': '',
                            'method': method, 'path': path, 'status': status
                        })
                        continue
                    m = pattern.search(line)
                    if m:
                        ts, user, method, path = m.groups()
                        entries.append({
                            'time': ts, 'user': user.strip(),
                            'ip': '',
                            'method': method, 'path': path, 'status': ''
                        })

            # 解析 IP
            ip_pattern = re.compile(r'(\d+\.\d+\.\d+\.\d+)\s+.*\[(\d+/\w+/\d+)')
            try:
                with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
                    for line in f:
                        m = ip_pattern.search(line)
                        if m:
                            ip = m.group(1)
                            date_part = m.group(2)
                            for entry in entries:
                                date_str = entry['time'][:10].replace('-', '/')
                                if date_str in date_part and not entry['ip']:
                                    entry['ip'] = ip
            except OSError:
                logger.debug('读取日志文件解析 IP 失败')
                pass

            return entries

        thread = WorkerThread(task)
        thread.finished.connect(self._on_logs_loaded)
        thread.error.connect(lambda e: self.log_count_label.setText(f'加载失败: {e}'))
        thread.start()

    def _on_logs_loaded(self, entries):
        self.log_data_cache = entries
        self._display_logs(entries)
        self.status_label.setText(f'✅ 已加载 {len(entries)} 条日志')

    def _display_logs(self, entries):
        self.log_table.setRowCount(len(entries))
        for i, e in enumerate(entries):
            self.log_table.setItem(i, 0, QTableWidgetItem(e.get('time', '')))
            self.log_table.setItem(i, 1, QTableWidgetItem(e.get('user', '')))
            self.log_table.setItem(i, 2, QTableWidgetItem(e.get('ip', '')))
            self.log_table.setItem(i, 3, QTableWidgetItem(e.get('method', '')))
            self.log_table.setItem(i, 4, QTableWidgetItem(e.get('path', '')))
            st = e.get('status', '')
            item = QTableWidgetItem(st)
            if st and st.startswith(('4', '5')):
                item.setForeground(QtGui.QColor('#ff4757'))
            elif st and st.startswith('3'):
                item.setForeground(QtGui.QColor('#ffa502'))
            elif st and st.startswith('2'):
                item.setForeground(QtGui.QColor('#2ed573'))
            self.log_table.setItem(i, 5, item)
        self.log_table.resizeColumnsToContents()
        self.log_count_label.setText(f'共 {len(entries)} 条日志记录')

    def _filter_logs(self, text):
        if not text:
            self._display_logs(self.log_data_cache)
            return
        filtered = [e for e in self.log_data_cache if
                    text.lower() in e.get('user', '').lower() or
                    text.lower() in e.get('path', '').lower() or
                    text.lower() in e.get('method', '').lower() or
                    text.lower() in e.get('ip', '').lower() or
                    text.lower() in e.get('status', '').lower() or
                    text.lower() in e.get('time', '').lower()]
        self._display_logs(filtered)

    def _export_logs(self):
        if not self.log_data_cache:
            QMessageBox.information(self, '提示', '没有日志数据可导出')
            return
        path, _ = QFileDialog.getSaveFileName(self, '导出日志 CSV', 'access_log.csv', 'CSV文件 (*.csv)')
        if not path:
            return
        try:
            with open(path, 'w', newline='', encoding='utf-8-sig') as f:
                writer = csv.writer(f)
                writer.writerow(['时间', '用户', 'IP', '方法', '路径', '状态码'])
                for e in self.log_data_cache:
                    writer.writerow([
                        e.get('time', ''),
                        e.get('user', ''),
                        e.get('ip', ''),
                        e.get('method', ''),
                        e.get('path', ''),
                        e.get('status', ''),
                    ])
            self.status_label.setText(f'✅ 已导出 {len(self.log_data_cache)} 条日志到: {path}')
        except Exception as e:
            QMessageBox.critical(self, '导出失败', str(e))


class UserEditDialog(QDialog):
    def __init__(self, parent, username, permissions, paths, mode, theme='深海蓝'):
        super().__init__(parent)
        self.setWindowTitle('添加用户' if mode == 'add' else '编辑用户')
        self.setMinimumWidth(400)
        self.mode = mode
        t = theme

        self.setStyleSheet(f"""
            QDialog {{ background: {THEMES[t]['bg']}; color: {THEMES[t]['text']}; }}
            QLabel {{ color: {THEMES[t]['text']}; font-size: 12px; }}
            QLineEdit, QComboBox {{ background: {THEMES[t]['input_bg']}; color: {THEMES[t]['text']};
                border: 1px solid {THEMES[t]['border']}; border-radius: 4px; padding: 4px 8px; font-size: 12px; min-height: 20px; }}
            QCheckBox {{ color: {THEMES[t]['text']}; font-size: 12px; spacing: 6px; }}
            QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 3px;
                border: 1px solid {THEMES[t]['border']}; background: {THEMES[t]['input_bg']}; }}
            QCheckBox::indicator:checked {{ background: {THEMES[t]['accent']}; border-color: {THEMES[t]['accent']}; }}
            QPushButton {{ background: {THEMES[t]['card_bg']}; color: {THEMES[t]['text']};
                border: 1px solid {THEMES[t]['border']}; padding: 5px 14px; border-radius: 4px; font-size: 12px; min-height: 22px; }}
            QPushButton:hover {{ background: {THEMES[t]['hover']}; border-color: {THEMES[t]['accent']}; }}
        """)

        layout = QFormLayout(self)

        self.user_edit = QLineEdit(username)
        self.pass_edit = QLineEdit()
        self.pass_edit.setEchoMode(QLineEdit.Password)
        if mode == 'edit':
            self.pass_edit.setPlaceholderText('留空不修改密码')

        perms = QWidget()
        perm_layout = QHBoxLayout(perms)
        perm_layout.setContentsMargins(0, 0, 0, 0)
        self.upload_cb = QCheckBox('上传')
        self.download_cb = QCheckBox('下载')
        self.video_cb = QCheckBox('视频')
        self.gallery_cb = QCheckBox('图库')
        self.modify_cb = QCheckBox('修改')
        self.modify_cb.setToolTip('允许新建、删除、移动、重命名文件')
        perm_layout.addWidget(self.upload_cb)
        perm_layout.addWidget(self.download_cb)
        perm_layout.addWidget(self.video_cb)
        perm_layout.addWidget(self.gallery_cb)
        perm_layout.addWidget(self.modify_cb)

        self.upload_cb.setChecked(permissions.get('upload', False))
        self.download_cb.setChecked(permissions.get('download', False))
        self.video_cb.setChecked(permissions.get('video', False))
        self.gallery_cb.setChecked(permissions.get('gallery', False))
        self.modify_cb.setChecked(permissions.get('modify', False))

        self.paths_edit = QLineEdit(', '.join(paths) if isinstance(paths, list) else (paths or ''))

        layout.addRow('用户名:', self.user_edit)
        if mode == 'add':
            layout.addRow('密码:', self.pass_edit)
        else:
            layout.addRow('新密码:', self.pass_edit)
        layout.addRow('权限:', perms)
        layout.addRow('访问路径:', self.paths_edit)
        layout.addRow('', QLabel('（多个路径用逗号分隔，留空为根目录）'))

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.validate)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def validate(self):
        if not self.user_edit.text().strip():
            QMessageBox.warning(self, '错误', '用户名不能为空')
            return
        if self.mode == 'add' and not self.pass_edit.text():
            QMessageBox.warning(self, '错误', '密码不能为空')
            return
        self.accept()

    def get_data(self):
        paths_str = self.paths_edit.text().strip()
        paths = [p.strip() for p in paths_str.split(',') if p.strip()]
        return {
            'username': self.user_edit.text().strip(),
            'password': self.pass_edit.text(),
            'permissions': {
                'upload': self.upload_cb.isChecked(),
                'download': self.download_cb.isChecked(),
                'video': self.video_cb.isChecked(),
                'gallery': self.gallery_cb.isChecked(),
                'modify': self.modify_cb.isChecked(),
            },
            'paths': paths,
        }

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
火山引擎 Seedance 2.0 多模态视频生成 GUI 工具
支持图片、视频、音频多模态素材生成视频
"""

import os
import sys
import base64
import json
import threading
import time
import tempfile
from datetime import datetime
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional

try:
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox, scrolledtext, simpledialog
    from PIL import Image, ImageTk
    import requests
except ImportError as e:
    print(f"缺少必需的库: {e}")
    print("请安装: pip install tkinter pillow requests")
    sys.exit(1)

try:
    from volcenginesdkarkruntime import Ark
except ImportError as e:
    Ark = None
    print("警告: 未安装火山方舟 Ark SDK")
    print("请安装: pip install 'volcengine-python-sdk[ark]'")
    print("将继续创建界面，但无法调用 API")

try:
    from volcenginesdkcore import Region, Credentials
    import tos
    from tos import TosClientV2
except ImportError:
    TOSClientV2 = None
    print("警告: 未安装 TOS SDK")
    print("请安装: pip install 'volcengine-python-sdk[tos]'")
    print("将继续创建界面，但无法上传文件到 TOS")


class SeedanceConfig:
    """Seedance 2.0 配置常量"""

    # 图片限制
    IMAGE_FORMATS = ['jpeg', 'png', 'webp', 'bmp', 'tiff', 'gif']
    IMAGE_MIN_SIZE = 300
    IMAGE_MAX_SIZE = 6000
    IMAGE_MIN_RATIO = 0.4
    IMAGE_MAX_RATIO = 2.5
    IMAGE_MAX_SIZE_MB = 30

    # 视频限制
    VIDEO_FORMATS = ['mp4', 'mov']
    VIDEO_RESOLUTIONS = ['480p', '720p']
    VIDEO_MIN_DURATION = 2
    VIDEO_MAX_DURATION = 15
    VIDEO_MAX_COUNT = 3
    VIDEO_MAX_TOTAL_DURATION = 15
    VIDEO_MIN_RATIO = 0.4
    VIDEO_MAX_RATIO = 2.5
    VIDEO_MIN_PIXELS = 409600
    VIDEO_MAX_PIXELS = 927408
    VIDEO_MAX_SIZE_MB = 50
    VIDEO_MIN_FPS = 24
    VIDEO_MAX_FPS = 60

    # 音频限制
    AUDIO_MAX_COUNT = 3

    # 图片数量限制
    IMAGE_MODE_FIRST_FRAME = 1  # 图生视频-首帧
    IMAGE_MODE_FIRST_AND_LAST = 2  # 图生视频-首尾帧
    IMAGE_MODE_MULTIMODAL_MIN = 1  # 多模态参考-最少
    IMAGE_MODE_MULTIMODAL_MAX = 9  # 多模态参考-最多

    # Ark SDK / API 配置默认值
    ARK_BASE_URL = 'https://ark.cn-beijing.volces.com/api/v3'
    DEFAULT_MODEL_ID = 'doubao-seedance-2-0-260128'
    POLL_INTERVAL_SECONDS = 30

    # TOS 配置
    TOS_ENDPOINT = 'https://tos-cn-beijing.volces.com'
    TOS_REGION = 'cn-beijing'
    DEFAULT_BUCKET = 'zfm-reference'


class ImageValidator:
    """图片验证器"""

    @staticmethod
    def validate_image(file_path: str) -> tuple[bool, str, Optional[dict]]:
        """
        验证图片是否符合要求

        Returns:
            (is_valid, error_message, image_info)
        """
        if not os.path.exists(file_path):
            return False, f"文件不存在: {file_path}", None

        # 检查文件大小
        file_size_mb = os.path.getsize(file_path) / (1024 * 1024)
        if file_size_mb > SeedanceConfig.IMAGE_MAX_SIZE_MB:
            return False, f"图片大小超过限制 ({file_size_mb:.2f}MB > {SeedanceConfig.IMAGE_MAX_SIZE_MB}MB)", None

        try:
            with Image.open(file_path) as img:
                width, height = img.size
                format_lower = img.format.lower() if img.format else ""

                # 检查格式
                if format_lower not in SeedanceConfig.IMAGE_FORMATS:
                    return False, f"不支持的图片格式: {format_lower}", None

                # 检查尺寸
                if width < SeedanceConfig.IMAGE_MIN_SIZE or height < SeedanceConfig.IMAGE_MIN_SIZE:
                    return False, f"图片尺寸太小 ({width}x{height} < {SeedanceConfig.IMAGE_MIN_SIZE}x{SeedanceConfig.IMAGE_MIN_SIZE})", None

                if width > SeedanceConfig.IMAGE_MAX_SIZE or height > SeedanceConfig.IMAGE_MAX_SIZE:
                    return False, f"图片尺寸太大 ({width}x{height} > {SeedanceConfig.IMAGE_MAX_SIZE}x{SeedanceConfig.IMAGE_MAX_SIZE})", None

                # 检查宽高比
                ratio = width / height
                if ratio < SeedanceConfig.IMAGE_MIN_RATIO or ratio > SeedanceConfig.IMAGE_MAX_RATIO:
                    return False, f"宽高比不符合要求 ({ratio:.2f} 不在 [{SeedanceConfig.IMAGE_MIN_RATIO}, {SeedanceConfig.IMAGE_MAX_RATIO}] 范围内)", None

                image_info = {
                    'width': width,
                    'height': height,
                    'format': format_lower,
                    'size_mb': file_size_mb,
                    'ratio': ratio
                }

                return True, "验证通过", image_info

        except Exception as e:
            return False, f"图片验证失败: {str(e)}", None

    @staticmethod
    def image_to_base64(file_path: str) -> Optional[str]:
        """将图片转换为 Base64 编码"""
        try:
            with open(file_path, 'rb') as f:
                image_data = f.read()
                return base64.b64encode(image_data).decode('utf-8')
        except Exception as e:
            print(f"图片编码失败: {e}")
            return None


class VideoValidator:
    """视频验证器"""

    @staticmethod
    def validate_video_url(url: str) -> tuple[bool, str]:
        """
        验证视频 URL 是否符合要求

        Returns:
            (is_valid, error_message)
        """
        if not url:
            return False, "视频 URL 不能为空"

        # 检查 URL 格式
        if not url.startswith(('http://', 'https://')):
            return False, "视频 URL 必须以 http:// 或 https:// 开头"

        # 检查文件扩展名
        url_lower = url.lower()
        has_valid_format = any(url_lower.endswith(f'.{fmt}') for fmt in SeedanceConfig.VIDEO_FORMATS)

        if not has_valid_format:
            return False, f"不支持的视频格式，仅支持: {', '.join(SeedanceConfig.VIDEO_FORMATS)}"

        return True, "验证通过"


class LogHandler:
    """日志处理器"""

    def __init__(self, text_widget):
        self.text_widget = text_widget
        self.queue = []
        self.lock = threading.Lock()

    def log(self, message: str, level: str = "INFO"):
        """添加日志消息"""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        formatted_message = f"[{timestamp}] [{level}] {message}"
        self.queue.append(formatted_message)

        # 在主线程中更新 UI
        self.text_widget.after(0, self._update_log)

    def _update_log(self):
        """更新日志显示"""
        with self.lock:
            while self.queue:
                message = self.queue.pop(0)
                self.text_widget.config(state=tk.NORMAL)
                self.text_widget.insert(tk.END, message + "\n")
                self.text_widget.config(state=tk.DISABLED)

                # 根据日志级别设置颜色
                if "ERROR" in message:
                    # 设置错误颜色
                    pass
                elif "WARNING" in message:
                    # 设置警告颜色
                    pass

                # 自动滚动到底部
                self.text_widget.see(tk.END)


class HistoryManager:
    """历史记录管理器，负责提交参数的持久化存储"""
    def __init__(self, filename="seedance_history.json"):
        self.filename = filename

    def save_record(self, params: dict, task_id: str):
        """保存单条生成记录"""
        records = self.load_records()
        record = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "task_id": task_id,
            "params": params
        }
        records.insert(0, record)  # 最新记录在最前
        # 仅保留最近 50 条，防止文件过大
        with open(self.filename, 'w', encoding='utf-8') as f:
            json.dump(records[:50], f, ensure_ascii=False, indent=4)

    def load_records(self) -> List[Dict]:
        """加载所有历史记录"""
        if not os.path.exists(self.filename):
            return []
        try:
            with open(self.filename, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            print(f"加载历史记录失败: {e}")
            return []


class SeedanceGUI:
    """Seedance 2.0 GUI 主界面"""

    def __init__(self, root):
        self.root = root
        self.root.title("火山引擎 Seedance 2.0 多模态视频生成工具")
        self.root.geometry("1400x900")

        # 数据存储
        self.selected_images = []  # 已选择的图片列表 -> 改为图片URL列表
        self.image_urls = []  # 图片 URL 列表
        self.video_urls = []  # 视频 URL 列表
        self.audio_urls = []  # 音频 URL 列表
        self.generation_mode = tk.StringVar(value="text_to_video")  # 生图模式
        self.active_poll_task_id = None
        self.poll_attempts = {}
        self.processed_tasks = set()
        self.history_manager = HistoryManager()

        # 创建界面
        self.create_widgets()

        # 初始化日志
        self.logger = LogHandler(self.log_text)
        self.logger.log("应用程序启动成功")

        # 检查 SDK
        self.check_sdk()

        # 初始化模式要求
        self.update_mode_requirements()
        self.refresh_history_list()

    def check_sdk(self):
        """检查火山方舟 Ark SDK 是否安装"""
        if Ark is not None:
            self.logger.log("火山方舟 Ark SDK 已安装")
        else:
            self.logger.log("警告: 未安装 volcenginesdkarkruntime SDK，API 调用功能将不可用", "WARNING")
            self.logger.log("请运行: pip install 'volcengine-python-sdk[ark]'", "WARNING")

    def create_widgets(self):
        """创建界面组件"""
        # 创建主框架
        main_frame = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        main_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        # 左侧面板：参数输入区域
        left_frame = ttk.Frame(main_frame, width=500)
        main_frame.add(left_frame, weight=1)

        # 右侧面板：预览和日志区域
        right_frame = ttk.Frame(main_frame)
        main_frame.add(right_frame, weight=2)

        # 创建左侧参数输入区域
        self.create_left_panel(left_frame)

        # 创建右侧预览和日志区域
        self.create_right_panel(right_frame)

    def create_left_panel(self, parent):
        """创建左侧参数输入面板"""
        # 添加滚动条
        canvas = tk.Canvas(parent)
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)

        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )

        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        # 标题
        title_label = ttk.Label(scrollable_frame, text="参数设置", font=("Arial", 14, "bold"))
        title_label.pack(pady=10)

        # API 配置区域
        self.create_api_config_section(scrollable_frame)

        # 生图模式选择
        self.create_generation_mode_section(scrollable_frame)

        # 提示词输入
        self.create_prompt_section(scrollable_frame)

        # 图片选择区域
        self.image_section = self.create_image_section(scrollable_frame)

        # 视频 URL 输入区域
        self.video_section = self.create_video_section(scrollable_frame)

        # 音频 URL 输入区域
        self.audio_section = self.create_audio_section(scrollable_frame)

        # 生成参数设置
        self.create_generation_params_section(scrollable_frame)

        # 操作按钮
        self.create_action_buttons(scrollable_frame)

    def create_api_config_section(self, parent):
        """创建 API 配置区域"""
        frame = ttk.LabelFrame(parent, text="API 配置", padding=10)
        frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Label(frame, text="ARK API Key:").grid(row=0, column=0, sticky=tk.W, pady=2)
        self.api_key_entry = ttk.Entry(frame, width=40, show="*")
        self.api_key_entry.grid(row=0, column=1, pady=2)
        self.api_key_entry.insert(0, os.getenv("ARK_API_KEY", ""))

        ttk.Label(frame, text="Base URL:").grid(row=1, column=0, sticky=tk.W, pady=2)
        self.base_url_entry = ttk.Entry(frame, width=40)
        self.base_url_entry.grid(row=1, column=1, pady=2)
        self.base_url_entry.insert(0, SeedanceConfig.ARK_BASE_URL)

        ttk.Label(frame, text="Model ID:").grid(row=2, column=0, sticky=tk.W, pady=2)
        self.model_id_entry = ttk.Entry(frame, width=40)
        self.model_id_entry.grid(row=2, column=1, pady=2)
        self.model_id_entry.insert(0, SeedanceConfig.DEFAULT_MODEL_ID)

        ttk.Label(frame, text="TOS Access Key:").grid(row=3, column=0, sticky=tk.W, pady=2)
        self.tos_ak_entry = ttk.Entry(frame, width=40, show="*")
        self.tos_ak_entry.grid(row=3, column=1, pady=2)

        ttk.Label(frame, text="TOS Secret Key:").grid(row=4, column=0, sticky=tk.W, pady=2)
        self.tos_sk_entry = ttk.Entry(frame, width=40, show="*")
        self.tos_sk_entry.grid(row=4, column=1, pady=2)

        ttk.Label(frame, text="TOS Bucket:").grid(row=5, column=0, sticky=tk.W, pady=2)
        self.tos_bucket_entry = ttk.Entry(frame, width=40)
        self.tos_bucket_entry.grid(row=5, column=1, pady=2)
        self.tos_bucket_entry.insert(0, SeedanceConfig.DEFAULT_BUCKET)

        ttk.Label(frame, text="TOS Endpoint:").grid(row=6, column=0, sticky=tk.W, pady=2)
        self.tos_endpoint_entry = ttk.Entry(frame, width=40)
        self.tos_endpoint_entry.grid(row=6, column=1, pady=2)
        self.tos_endpoint_entry.insert(0, SeedanceConfig.TOS_ENDPOINT)

        ttk.Label(frame, text="说明: 如果未填写 API Key，将使用环境变量 ARK_API_KEY。").grid(row=7, column=0, columnspan=2, sticky=tk.W, pady=4)

    def create_generation_mode_section(self, parent):
        """创建生图模式选择区域"""
        frame = ttk.LabelFrame(parent, text="生图模式", padding=10)
        frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Label(frame, text="选择生成模式:").pack(anchor=tk.W)

        modes = [
            ("文生视频", "text_to_video"),
            ("图生视频-首帧", "image_to_video_first"),
            ("图生视频-首尾帧", "image_to_video_first_last"),
            ("多模态参考", "multimodal_reference"),
            ("编辑视频", "edit_video"),
            ("延长视频", "extend_video"),
            ("联网搜索", "web_search")
        ]

        for text, value in modes:
            ttk.Radiobutton(
                frame,
                text=text,
                variable=self.generation_mode,
                value=value,
                command=self.update_mode_requirements
            ).pack(anchor=tk.W, padx=10)

        # 模式要求说明
        self.mode_requirements_label = ttk.Label(frame, text="模式要求: 文生视频 - 仅需文本提示词", foreground="blue")
        self.mode_requirements_label.pack(anchor=tk.W, pady=5)

    def create_prompt_section(self, parent):
        """创建提示词输入区域"""
        frame = ttk.LabelFrame(parent, text="提示词", padding=10)
        frame.pack(fill=tk.X, padx=5, pady=5)

        ttk.Label(frame, text="输入视频生成提示词:").pack(anchor=tk.W)

        self.prompt_text = scrolledtext.ScrolledText(frame, height=4, width=50)
        self.prompt_text.pack(fill=tk.X, pady=5)
        self.prompt_text.insert("1.0", "一个美丽的日出场景，太阳从山后升起，金色的阳光洒满大地")

    def create_image_section(self, parent):
        """创建图片选择区域"""
        frame = ttk.LabelFrame(parent, text="图片素材 (本地文件)", padding=10)
        # frame.pack(fill=tk.X, padx=5, pady=5)  # 移除pack，由update_input_visibility控制

        # 图片数量限制显示
        self.image_limit_label = ttk.Label(frame, text="已添加: 0/9 个图片")
        self.image_limit_label.pack(anchor=tk.W)

        # 文件选择
        file_frame = ttk.Frame(frame)
        file_frame.pack(fill=tk.X, pady=5)

        ttk.Label(file_frame, text="选择图片文件:").pack(side=tk.LEFT)
        ttk.Button(file_frame, text="选择文件", command=self.select_image_file, width=10).pack(side=tk.LEFT)

        # 图片列表
        self.image_listbox = tk.Listbox(frame, height=5, selectmode=tk.SINGLE)
        self.image_listbox.pack(fill=tk.X, pady=5)

        # 删除按钮
        ttk.Button(frame, text="删除选中", command=self.remove_image_url).pack(anchor=tk.W)

        return frame

    def create_video_section(self, parent):
        """创建视频选择区域"""
        frame = ttk.LabelFrame(parent, text="视频素材 (本地文件)", padding=10)
        # frame.pack(fill=tk.X, padx=5, pady=5)  # 移除pack，由update_input_visibility控制

        # 视频数量限制
        self.video_limit_label = ttk.Label(frame, text="已添加: 0/3 个视频 (总时长不超过 15s)")
        self.video_limit_label.pack(anchor=tk.W)

        # 文件选择
        file_frame = ttk.Frame(frame)
        file_frame.pack(fill=tk.X, pady=5)

        ttk.Label(file_frame, text="选择视频文件:").pack(side=tk.LEFT)
        ttk.Button(file_frame, text="选择文件", command=self.select_video_file, width=10).pack(side=tk.LEFT)

        # 视频列表
        self.video_listbox = tk.Listbox(frame, height=3)
        self.video_listbox.pack(fill=tk.X, pady=5)

        # 删除按钮
        ttk.Button(frame, text="删除选中", command=self.remove_video_url).pack(anchor=tk.W)

        return frame

    def create_audio_section(self, parent):
        """创建音频选择区域"""
        frame = ttk.LabelFrame(parent, text="音频素材 (本地文件, 可选)", padding=10)
        # frame.pack(fill=tk.X, padx=5, pady=5)  # 移除pack，由update_input_visibility控制

        # 音频数量限制
        self.audio_limit_label = ttk.Label(frame, text="已添加: 0/3 个音频")
        self.audio_limit_label.pack(anchor=tk.W)

        # 文件选择
        file_frame = ttk.Frame(frame)
        file_frame.pack(fill=tk.X, pady=5)

        ttk.Label(file_frame, text="选择音频文件:").pack(side=tk.LEFT)
        ttk.Button(file_frame, text="选择文件", command=self.select_audio_file, width=10).pack(side=tk.LEFT)

        # 音频列表
        self.audio_listbox = tk.Listbox(frame, height=2)
        self.audio_listbox.pack(fill=tk.X, pady=5)

        # 删除按钮
        ttk.Button(frame, text="删除选中", command=self.remove_audio_url).pack(anchor=tk.W)

        return frame

    def create_generation_params_section(self, parent):
        """创建生成参数设置区域"""
        frame = ttk.LabelFrame(parent, text="生成参数", padding=10)
        frame.pack(fill=tk.X, padx=5, pady=5)

        # 视频时长
        duration_frame = ttk.Frame(frame)
        duration_frame.pack(fill=tk.X, pady=2)

        ttk.Label(duration_frame, text="视频时长 (秒):").pack(side=tk.LEFT)
        self.duration_var = tk.StringVar(value="5")
        duration_spinbox = ttk.Spinbox(
            duration_frame,
            from_=2,
            to=15,
            textvariable=self.duration_var,
            width=10
        )
        duration_spinbox.pack(side=tk.LEFT, padx=5)

        # 生成数量
        count_frame = ttk.Frame(frame)
        count_frame.pack(fill=tk.X, pady=2)

        ttk.Label(count_frame, text="生成数量:").pack(side=tk.LEFT)
        self.count_var = tk.StringVar(value="1")
        count_spinbox = ttk.Spinbox(
            count_frame,
            from_=1,
            to=4,
            textvariable=self.count_var,
            width=10
        )
        count_spinbox.pack(side=tk.LEFT, padx=5)

        # 分辨率
        res_frame = ttk.Frame(frame)
        res_frame.pack(fill=tk.X, pady=2)

        ttk.Label(res_frame, text="分辨率:").pack(side=tk.LEFT)
        self.resolution_var = tk.StringVar(value="720p")
        resolution_combo = ttk.Combobox(
            res_frame,
            textvariable=self.resolution_var,
            values=["480p", "720p"],
            state="readonly",
            width=8
        )
        resolution_combo.pack(side=tk.LEFT, padx=5)

        # 宽高比
        ratio_frame = ttk.Frame(frame)
        ratio_frame.pack(fill=tk.X, pady=2)

        ttk.Label(ratio_frame, text="宽高比:").pack(side=tk.LEFT)
        self.aspect_ratio_var = tk.StringVar(value="16:9")

        ratios = ["16:9", "9:16", "4:3", "3:4", "1:1", "21:9"]
        ratio_combo = ttk.Combobox(
            ratio_frame,
            textvariable=self.aspect_ratio_var,
            values=ratios,
            state="readonly",
            width=8
        )
        ratio_combo.pack(side=tk.LEFT, padx=5)

    def create_action_buttons(self, parent):
        """创建操作按钮"""
        button_frame = ttk.Frame(parent)
        button_frame.pack(fill=tk.X, padx=5, pady=10)

        self.generate_button = ttk.Button(button_frame, text="生成视频", command=self.generate_video, width=20)
        self.generate_button.pack(side=tk.LEFT, padx=5)
        self.query_button = ttk.Button(button_frame, text="查询任务状态", command=self.query_task_status, width=20)
        self.query_button.pack(side=tk.LEFT, padx=5)
        ttk.Button(button_frame, text="清空日志", command=self.clear_log, width=20).pack(side=tk.LEFT, padx=5)

    def create_right_panel(self, parent):
        """创建右侧预览和日志面板"""
        # 使用上下分割
        paned_window = ttk.PanedWindow(parent, orient=tk.VERTICAL)
        paned_window.pack(fill=tk.BOTH, expand=True)

        # 上部：预览区域
        preview_frame = ttk.LabelFrame(paned_window, text="预览区域", padding=10)
        paned_window.add(preview_frame, weight=2)

        self.create_preview_area(preview_frame)

        # 下部：日志区域
        log_frame = ttk.LabelFrame(paned_window, text="日志区域 (实时滚动)", padding=10)
        paned_window.add(log_frame, weight=1)

        self.create_log_area(log_frame)

    def create_preview_area(self, parent):
        """创建预览区域"""
        # 创建 Notebook 用于多个预览标签
        self.preview_notebook = ttk.Notebook(parent)
        self.preview_notebook.pack(fill=tk.BOTH, expand=True)

        # 图片预览标签
        image_frame = ttk.Frame(self.preview_notebook)
        self.preview_notebook.add(image_frame, text="图片预览")

        # 图片预览画布
        self.image_canvas = tk.Canvas(image_frame, bg="white")
        self.image_canvas.pack(fill=tk.BOTH, expand=True)

        # 视频预览标签
        video_frame = ttk.Frame(self.preview_notebook)
        self.preview_notebook.add(video_frame, text="视频预览")

        self.video_info_text = scrolledtext.ScrolledText(video_frame, height=10, width=50)
        self.video_info_text.pack(fill=tk.BOTH, expand=True)
        self.video_info_text.insert("1.0", "视频 URL 列表将显示在这里...")

        # 生成结果标签
        result_frame = ttk.Frame(self.preview_notebook)
        self.preview_notebook.add(result_frame, text="生成结果")

        # --- 提交快照区域 (Submission Snapshot) ---
        snapshot_frame = ttk.LabelFrame(result_frame, text="当前提交快照", padding=10)
        snapshot_frame.pack(fill=tk.X, pady=(0, 15))

        self.snap_prompt = tk.Text(snapshot_frame, height=3, width=60, wrap=tk.WORD, state=tk.DISABLED, bg="#f0f0f0")
        self.snap_prompt.pack(fill=tk.X, pady=(0, 5))

        self.snap_assets = ttk.Label(snapshot_frame, text="素材: 无", foreground="gray")
        self.snap_assets.pack(anchor=tk.W)

        # --- 结果展示区域 (Result Display) ---
        result_display_frame = ttk.LabelFrame(result_frame, text="生成成果预览", padding=10)
        result_display_frame.pack(fill=tk.BOTH, expand=True)

        self.result_text = scrolledtext.ScrolledText(result_display_frame, height=10, width=50)
        self.result_text.pack(fill=tk.BOTH, expand=True)
        self.result_text.insert("1.0", "视频生成结果将显示在这里...")

        # 自动播放/快速打开按钮
        self.play_btn = ttk.Button(result_display_frame, text="立即播放视频", state=tk.DISABLED, command=self.play_last_video)
        self.play_btn.pack(pady=10)

        # 历史记录区域 (移至下方)
        history_frame = ttk.LabelFrame(result_frame, text="提交历史", padding=10)
        history_frame.pack(fill=tk.X, pady=(15, 0))

        self.history_listbox = tk.Listbox(history_frame, height=8)
        self.history_listbox.pack(fill=tk.X, pady=5)
        
        btn_frame = ttk.Frame(history_frame)
        btn_frame.pack(fill=tk.X)
        ttk.Button(btn_frame, text="回填参数", command=self.load_selected_history).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="刷新历史", command=self.refresh_history_list).pack(side=tk.LEFT, padx=5)

        ttk.Label(result_frame, text="任务 ID 列表:").pack(anchor=tk.W, pady=(10, 0))
        self.task_listbox = tk.Listbox(result_frame, height=5)
        self.task_listbox.pack(fill=tk.BOTH, expand=False, pady=5)
        ttk.Button(result_frame, text="查询选中任务状态", command=self.query_selected_task, width=20).pack(pady=(0, 5))

    def create_log_area(self, parent):
        """创建日志区域"""
        self.log_text = scrolledtext.ScrolledText(parent, height=15, width=80, state=tk.DISABLED)
        self.log_text.pack(fill=tk.BOTH, expand=True)

        # 配置日志标签颜色
        self.log_text.tag_config("ERROR", foreground="red")
        self.log_text.tag_config("WARNING", foreground="orange")
        self.log_text.tag_config("INFO", foreground="black")
        self.log_text.tag_config("SUCCESS", foreground="green")

    # ==================== 事件处理函数 ====================

    def update_mode_requirements(self):
        """根据选择的模式更新要求和UI"""
        mode = self.generation_mode.get()

        requirements = {
            "text_to_video": "文生视频 - 仅需文本提示词",
            "image_to_video_first": "图生视频-首帧 - 需要1张图片URL",
            "image_to_video_first_last": "图生视频-首尾帧 - 需要2张图片URL",
            "multimodal_reference": "多模态参考 - 需要1-9张图片URL，可选视频和音频",
            "edit_video": "编辑视频 - 需要视频URL",
            "extend_video": "延长视频 - 需要视频URL",
            "web_search": "联网搜索 - 需要搜索关键词或URL"
        }

        self.mode_requirements_label.config(text=f"模式要求: {requirements.get(mode, '未知模式')}")

        # 根据模式显示/隐藏输入区域
        self.update_input_visibility(mode)

    def update_image_limit(self):
        """更新图片数量限制"""
        mode = self.generation_mode.get()

        if mode == "image_to_video_first":
            max_count = 1
        elif mode == "image_to_video_first_last":
            max_count = 2
        elif mode == "multimodal_reference":
            max_count = 9
        else:
            max_count = 0

        # 更新标签
        self.image_limit_label.config(text=f"已添加: {len(self.image_urls)}/{max_count} 个图片")

    def update_input_visibility(self, mode):
        """根据模式更新输入区域的可见性"""
        # 默认隐藏所有
        self.image_section.pack_forget()
        self.video_section.pack_forget()
        self.audio_section.pack_forget()

        if mode in ["image_to_video_first", "image_to_video_first_last"]:
            self.image_section.pack(fill=tk.X, padx=5, pady=5)
            self.update_image_limit()
        elif mode == "multimodal_reference":
            self.image_section.pack(fill=tk.X, padx=5, pady=5)
            self.video_section.pack(fill=tk.X, padx=5, pady=5)
            self.audio_section.pack(fill=tk.X, padx=5, pady=5)
            self.update_image_limit()
            self.update_video_limit()
            self.update_audio_limit()
        elif mode in ["edit_video", "extend_video"]:
            self.video_section.pack(fill=tk.X, padx=5, pady=5)
        elif mode == "web_search":
            # 联网搜索可能需要额外的输入，这里暂时不显示特定区域
            pass

    def remove_image_url(self):
        """删除选中的图片 URL"""
        selection = self.image_listbox.curselection()
        if not selection:
            return

        index = selection[0]
        url = self.image_urls.pop(index)
        self.image_listbox.delete(index)

        self.update_image_limit()
        self.logger.log(f"删除图片: {url}", "INFO")
    def add_image_url(self):
        """添加图片 URL"""
        mode = self.generation_mode.get()

        # 确定最大数量
        if mode == "image_to_video_first":
            max_count = 1
        elif mode == "image_to_video_first_last":
            max_count = 2
        elif mode == "multimodal_reference":
            max_count = 9
        else:
            max_count = 0

        if len(self.image_urls) >= max_count:
            messagebox.showwarning("警告", f"已达到最大图片数量限制 ({max_count} 个)")
            return

        url = self.image_url_entry.get().strip()
        if not url:
            return

        if not url.startswith(('http://', 'https://')):
            messagebox.showerror("错误", "图片 URL 必须以 http:// 或 https:// 开头")
            return

        self.image_urls.append(url)
        self.image_listbox.insert(tk.END, url)
        self.image_url_entry.delete(0, tk.END)

        self.update_image_limit()
        self.preview_images()
        self.logger.log(f"添加图片 URL: {url}", "SUCCESS")

    def select_image_file(self):
        """选择图片文件并上传到TOS"""
        mode = self.generation_mode.get()

        # 确定最大数量
        if mode == "image_to_video_first":
            max_count = 1
        elif mode == "image_to_video_first_last":
            max_count = 2
        elif mode == "multimodal_reference":
            max_count = 9
        else:
            max_count = 0

        if len(self.image_urls) >= max_count:
            messagebox.showwarning("警告", f"已达到最大图片数量限制 ({max_count} 个)")
            return

        file_path = filedialog.askopenfilename(
            title="选择图片文件",
            filetypes=[("图片文件", "*.jpg *.jpeg *.png *.webp *.bmp *.tiff *.gif")]
        )
        if not file_path:
            return

        # 验证图片
        is_valid, error_msg, image_info = ImageValidator.validate_image(file_path)
        if not is_valid:
            messagebox.showerror("验证失败", error_msg)
            self.logger.log(f"图片验证失败: {file_path} - {error_msg}", "ERROR")
            return

        # 上传到TOS
        tos_url = self.upload_to_tos(file_path)
        if tos_url:
            self.image_urls.append(tos_url)
            self.image_listbox.insert(tk.END, tos_url)
            self.update_image_limit()
            self.preview_images()
            self.logger.log(f"添加图片: {tos_url}", "SUCCESS")

    def remove_image_url(self):
        """删除选中的图片 URL"""
        selection = self.image_listbox.curselection()
        if not selection:
            return

        index = selection[0]
        url = self.image_urls.pop(index)
        self.image_listbox.delete(index)

        self.update_image_limit()
        self.preview_images()
        self.logger.log(f"删除图片 URL: {url}", "INFO")

    def preview_images(self):
        """预览已添加的图片 URL"""
        self.image_canvas.delete("all")

        if not self.image_urls:
            return

        # 显示图片 URL 列表
        y = 10
        for idx, url in enumerate(self.image_urls):
            self.image_canvas.create_text(
                10, y,
                text=f"{idx + 1}. {url}",
                anchor=tk.NW,
                fill="black"
            )
            y += 20

    def add_video_url(self):
        """添加视频 URL"""
        if len(self.video_urls) >= SeedanceConfig.VIDEO_MAX_COUNT:
            messagebox.showwarning("警告", f"最多只能添加 {SeedanceConfig.VIDEO_MAX_COUNT} 个视频")
            return

        url = self.video_url_entry.get().strip()
        if not url:
            return

        # 验证 URL
        is_valid, error_msg = VideoValidator.validate_video_url(url)
        if not is_valid:
            messagebox.showerror("验证失败", error_msg)
            self.logger.log(f"视频 URL 验证失败: {url} - {error_msg}", "ERROR")
            return

        self.video_urls.append(url)
        self.video_listbox.insert(tk.END, url)
        self.video_url_entry.delete(0, tk.END)

        self.update_video_limit()
        self.logger.log(f"添加视频 URL: {url}", "SUCCESS")
        self.update_video_preview()

    def select_video_file(self):
        """选择视频文件并上传到TOS"""
        if len(self.video_urls) >= SeedanceConfig.VIDEO_MAX_COUNT:
            messagebox.showwarning("警告", f"最多只能添加 {SeedanceConfig.VIDEO_MAX_COUNT} 个视频")
            return

        file_path = filedialog.askopenfilename(
            title="选择视频文件",
            filetypes=[("视频文件", "*.mp4 *.mov")]
        )
        if not file_path:
            return

        # 检查文件大小
        file_size_mb = os.path.getsize(file_path) / (1024 * 1024)
        if file_size_mb > SeedanceConfig.VIDEO_MAX_SIZE_MB:
            messagebox.showerror("验证失败", f"视频大小超过限制 ({file_size_mb:.2f}MB > {SeedanceConfig.VIDEO_MAX_SIZE_MB}MB)")
            self.logger.log(f"视频大小超过限制: {file_path}", "ERROR")
            return

        # 上传到TOS
        tos_url = self.upload_to_tos(file_path)
        if tos_url:
            self.video_urls.append(tos_url)
            self.video_listbox.insert(tk.END, tos_url)
            self.update_video_limit()
            self.update_video_preview()
            self.logger.log(f"添加视频: {tos_url}", "SUCCESS")

    def remove_video_url(self):
        """删除选中的视频 URL"""
        selection = self.video_listbox.curselection()
        if not selection:
            return

        index = selection[0]
        url = self.video_urls.pop(index)
        self.video_listbox.delete(index)

        self.update_video_limit()
        self.logger.log(f"删除视频: {url}", "INFO")
        self.update_video_preview()

    def update_video_limit(self):
        """更新视频数量限制显示"""
        self.video_limit_label.config(
            text=f"已添加: {len(self.video_urls)}/{SeedanceConfig.VIDEO_MAX_COUNT} 个视频 (总时长不超过 {SeedanceConfig.VIDEO_MAX_TOTAL_DURATION}s)"
        )

    def update_video_preview(self):
        """更新视频预览"""
        self.video_info_text.delete("1.0", tk.END)

        if not self.video_urls:
            self.video_info_text.insert("1.0", "视频 URL 列表将显示在这里...")
            return

        content = "已添加的视频 URL:\n\n"
        for idx, url in enumerate(self.video_urls, 1):
            content += f"{idx}. {url}\n"

        self.video_info_text.insert("1.0", content)

    def add_audio_url(self):
        """添加音频 URL"""
        if len(self.audio_urls) >= SeedanceConfig.AUDIO_MAX_COUNT:
            messagebox.showwarning("警告", f"最多只能添加 {SeedanceConfig.AUDIO_MAX_COUNT} 个音频")
            return

        url = self.audio_url_entry.get().strip()
        if not url:
            return

        if not url.startswith(('http://', 'https://')):
            messagebox.showerror("错误", "音频 URL 必须以 http:// 或 https:// 开头")
            return

        self.audio_urls.append(url)
        self.audio_listbox.insert(tk.END, url)
        self.audio_url_entry.delete(0, tk.END)

        self.update_audio_limit()
        self.logger.log(f"添加音频 URL: {url}", "SUCCESS")

    def select_audio_file(self):
        """选择音频文件并上传到TOS"""
        if len(self.audio_urls) >= SeedanceConfig.AUDIO_MAX_COUNT:
            messagebox.showwarning("警告", f"最多只能添加 {SeedanceConfig.AUDIO_MAX_COUNT} 个音频")
            return

        file_path = filedialog.askopenfilename(
            title="选择音频文件",
            filetypes=[("音频文件", "*.mp3 *.wav *.flac *.aac *.ogg")]
        )
        if not file_path:
            return

        # 上传到TOS（音频没有大小限制检查，假设合理）
        tos_url = self.upload_to_tos(file_path)
        if tos_url:
            self.audio_urls.append(tos_url)
            self.audio_listbox.insert(tk.END, tos_url)
            self.update_audio_limit()
            self.logger.log(f"添加音频: {tos_url}", "SUCCESS")

    def remove_audio_url(self):
        """删除选中的音频 URL"""
        selection = self.audio_listbox.curselection()
        if not selection:
            return

        index = selection[0]
        url = self.audio_urls.pop(index)
        self.audio_listbox.delete(index)

        self.update_audio_limit()
        self.logger.log(f"删除音频: {url}", "INFO")

    def update_audio_limit(self):
        """更新音频数量限制显示"""
        self.audio_limit_label.config(
            text=f"已添加: {len(self.audio_urls)}/{SeedanceConfig.AUDIO_MAX_COUNT} 个音频"
        )

    def refresh_history_list(self):
        """刷新历史记录列表显示"""
        self.history_listbox.delete(0, tk.END)
        records = self.history_manager.load_records()
        for rec in records:
            display_text = f"[{rec['timestamp']}] ID: {rec['task_id']} | Mode: {rec['params']['mode']} | Prompt: {rec['params']['prompt'][:20]}..."
            self.history_listbox.insert(tk.END, display_text)

    def load_selected_history(self):
        """将选中的历史记录参数回填到界面"""
        selection = self.history_listbox.curselection()
        if not selection:
            messagebox.showinfo("提示", "请先选择一条历史记录")
            return

        records = self.history_manager.load_records()
        idx = selection[0]
        if idx >= len(records): return
        
        rec = records[idx]
        params = rec['params']

        # 1. 回填提示词
        self.prompt_text.delete("1.0", tk.END)
        self.prompt_text.insert("1.0", params.get('prompt', ''))

        # 2. 回填模式并更新UI可见性
        self.generation_mode.set(params.get('mode', 'text_to_video'))
        self.update_mode_requirements()

        # 3. 回填素材 URL
        self.image_urls = list(params.get('image_urls', []))
        self.image_listbox.delete(0, tk.END)
        for url in self.image_urls:
            self.image_listbox.insert(tk.END, url)
        self.update_image_limit()

        self.video_urls = list(params.get('video_urls', []))
        self.video_listbox.delete(0, tk.END)
        for url in self.video_urls:
            self.video_listbox.insert(tk.END, url)
        self.update_video_limit()

        self.audio_urls = list(params.get('audio_urls', []))
        self.audio_listbox.delete(0, tk.END)
        for url in self.audio_urls:
            self.audio_listbox.insert(tk.END, url)
        self.update_audio_limit()

        # 4. 回填生成参数
        self.duration_var.set(params.get('duration', '5'))
        self.count_var.set(params.get('count', '1'))
        self.resolution_var.set(params.get('resolution', '720p'))
        self.aspect_ratio_var.set(params.get('ratio', '16:9'))

        self.logger.log(f"已回填历史记录 {rec['task_id']} 的参数", "SUCCESS")

    def play_last_video(self):
        """播放最后一次生成的视频"""
        # 从结果文本中尝试提取 URL
        content = self.result_text.get("1.0", tk.END)
        import re
        urls = re.findall(r'https?://\S+', content)
        if urls:
            import webbrowser
            webbrowser.open(urls[0])
            self.logger.log(f"正在打开视频: {urls[0]}", "INFO")
        else:
            messagebox.showinfo("提示", "未在结果中找到可播放的视频链接")

    def update_submission_snapshot(self):
        """更新提交快照区域的内容"""
        # 更新 Prompt
        prompt = self.prompt_text.get("1.0", tk.END).strip()
        self.snap_prompt.config(state=tk.NORMAL)
        self.snap_prompt.delete("1.0", tk.END)
        self.snap_prompt.insert("1.0", prompt)
        self.snap_prompt.config(state=tk.DISABLED)

        # 更新素材列表
        assets = []
        if self.image_urls: assets.append(f"图片({len(self.image_urls)})")
        if self.video_urls: assets.append(f"视频({len(self.video_urls)})")
        if self.audio_urls: assets.append(f"音频({len(self.audio_urls)})")
        
        asset_text = "素材: " + ", ".join(assets) if assets else "素材: 无"
        self.snap_assets.config(text=asset_text)

    def clear_log(self):
        """清空日志"""
        self.log_text.config(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.config(state=tk.DISABLED)
        self.logger.log("日志已清空", "INFO")

    # ==================== API 调用函数 ====================

    def get_ark_client(self):
        """获取 Ark SDK 客户端实例"""
        api_key = self.api_key_entry.get().strip() or os.getenv("ARK_API_KEY", "")
        base_url = self.base_url_entry.get().strip() or SeedanceConfig.ARK_BASE_URL
        model_id = self.model_id_entry.get().strip() or SeedanceConfig.DEFAULT_MODEL_ID

        if not api_key:
            raise ValueError("请填写 ARK API Key，或在环境变量 ARK_API_KEY 中配置")
        if not base_url:
            raise ValueError("请填写 Base URL")
        if not model_id:
            raise ValueError("请填写 Model ID")

        if Ark is None:
            raise ImportError("未安装 volcenginesdkarkruntime SDK，请运行 pip install 'volcengine-python-sdk[ark]'")

        client = Ark(base_url=base_url, api_key=api_key)
        return client, model_id

    def build_ark_request_payload(self, model_id: str) -> dict:
        """构建 Ark Content Generation API 请求参数"""
        prompt = self.prompt_text.get("1.0", tk.END).strip()
        mode = self.generation_mode.get()

        payload = {
            "model": model_id,
            "content": []
        }

        # 根据模式添加内容
        if mode == "text_to_video":
            # 文生视频：仅文本
            payload["content"].append({
                "type": "text",
                "text": prompt
            })
        elif mode == "multimodal_reference":
            # 多模态参考：文本 + 图片 + 视频 + 音频
            payload["content"].append({
                "type": "text",
                "text": prompt
            })
            for url in self.image_urls:
                payload["content"].append({
                    "type": "image_url",
                    "image_url": {"url": url},
                    "role": "reference_image"
                })
            for url in self.video_urls:
                payload["content"].append({
                    "type": "video_url",
                    "video_url": {"url": url},
                    "role": "reference_video"
                })
            for url in self.audio_urls:
                payload["content"].append({
                    "type": "audio_url",
                    "audio_url": {"url": url},
                    "role": "reference_audio"
                })
        elif mode in ["edit_video", "extend_video"]:
            # 编辑/延长视频：文本 + 视频
            payload["content"].append({
                "type": "text",
                "text": prompt
            })
            for url in self.video_urls:
                payload["content"].append({
                    "type": "video_url",
                    "video_url": {"url": url},
                    "role": "reference_video"
                })
        elif mode == "web_search":
            # 联网搜索：文本 + 可能需要搜索参数
            payload["content"].append({
                "type": "text",
                "text": prompt
            })
            # 这里可能需要添加搜索相关的参数

        # 添加音频参考（如果有）
        if self.audio_urls:
            for url in self.audio_urls:
                payload["content"].append({
                    "type": "audio_url",
                    "audio_url": {"url": url},
                    "role": "reference_audio"
                })

        # 生成参数
        try:
            duration_value = int(self.duration_var.get())
            if (
                mode not in ["edit_video", "extend_video", "web_search"]
                and not self.video_urls
                and 2 <= duration_value <= 15
            ):
                payload["duration"] = duration_value
        except ValueError:
            pass

        payload["ratio"] = self.aspect_ratio_var.get()

        return payload

    def build_request_payload(self):
        """构建 API 请求参数"""
        payload = {
            "prompt": self.prompt_text.get("1.0", tk.END).strip(),
            "req_key": f"seedance_{int(time.time())}"
        }

        # 添加图片
        if self.selected_images:
            images = []
            for img_data in self.selected_images:
                base64_data = ImageValidator.image_to_base64(img_data['path'])
                if base64_data:
                    images.append({
                        "type": "image_base64",
                        "image_base64": base64_data
                    })
            payload["seedance_input"] = {"images": images}

        # 添加视频
        if self.video_urls:
            payload.setdefault("seedance_input", {})["videos"] = [
                {"type": "video_url", "video_url": url}
                for url in self.video_urls
            ]

        # 添加音频
        if self.audio_urls:
            payload.setdefault("seedance_input", {})["audios"] = [
                {"type": "audio_url", "audio_url": url}
                for url in self.audio_urls
            ]

        return payload

    def generate_video(self):
        """生成视频"""
        mode = self.generation_mode.get()

        # 根据模式验证输入
        if mode == "text_to_video":
            # 仅需文本提示词
            pass
        elif mode in ["image_to_video_first", "image_to_video_first_last", "multimodal_reference"]:
            if not self.image_urls:
                messagebox.showwarning("警告", "请添加图片 URL")
                return
        elif mode in ["edit_video", "extend_video"]:
            if not self.video_urls:
                messagebox.showwarning("警告", "请添加视频 URL")
                return
        elif mode == "web_search":
            # 可能需要额外的验证
            pass

        # 在新线程中执行 API 调用
        self.generate_button.config(state=tk.DISABLED)
        thread = threading.Thread(target=self._generate_video_thread)
        thread.daemon = True
        thread.start()

    def _generate_video_thread(self):
        """生成视频线程函数"""
        try:
            self.logger.log("开始生成视频...", "INFO")

            client, model_id = self.get_ark_client()
            payload = self.build_ark_request_payload(model_id)
            self.logger.log(f"请求参数: {json.dumps(payload, ensure_ascii=False)[:2000]}", "INFO")

            self.logger.log("正在调用 Ark API...", "INFO")
            create_result = client.content_generation.tasks.create(**payload)
            self.logger.log("API 请求已发送", "SUCCESS")

            # 解析任务结果
            task_id = None
            if isinstance(create_result, dict):
                task_id = create_result.get('id') or create_result.get('task_id')
            else:
                task_id = getattr(create_result, 'id', None) or getattr(create_result, 'task_id', None)

            self.logger.log(f"任务创建成功，任务 ID: {task_id}", "SUCCESS")
            if task_id:
                # 更新提交快照 (新增)
                self.root.after(0, self.update_submission_snapshot)

                # 保存历史记录
                params_snapshot = {
                    "prompt": self.prompt_text.get("1.0", tk.END).strip(),
                    "mode": self.generation_mode.get(),
                    "image_urls": list(self.image_urls),
                    "video_urls": list(self.video_urls),
                    "audio_urls": list(self.audio_urls),
                    "duration": self.duration_var.get(),
                    "count": self.count_var.get(),
                    "resolution": self.resolution_var.get(),
                    "ratio": self.aspect_ratio_var.get()
                }
                self.history_manager.save_record(params_snapshot, task_id)

                self.root.after(0, lambda: self.add_task_id_to_list(task_id))
            self.root.after(0, lambda: self.display_result({
                "status": "success",
                "message": "视频生成任务已提交",
                "task_id": task_id or "unknown",
                "raw_response": str(create_result),
                "poll_attempts": 0
            }))

            if task_id:
                self.logger.log(f"将在 {SeedanceConfig.POLL_INTERVAL_SECONDS} 秒后自动查询任务状态...", "INFO")
                self.root.after(SeedanceConfig.POLL_INTERVAL_SECONDS * 1000, lambda: self._start_auto_poll_task(task_id))
        except Exception as e:
            error_msg = str(e)
            self.logger.log(f"生成视频失败: {error_msg}", "ERROR")
            self.root.after(0, lambda: messagebox.showerror("错误", f"生成视频失败: {error_msg}"))
        finally:
            self.root.after(0, lambda: self.generate_button.config(state=tk.NORMAL))

    def display_result(self, result):
        """显示生成结果"""
        self.result_text.delete("1.0", tk.END)

        content = f"生成结果:\n\n"
        content += f"状态: {result.get('status', 'unknown')}\n"
        content += f"消息: {result.get('message', '')}\n"

        if 'task_id' in result:
            content += f"任务 ID: {result['task_id']}\n"

        if 'task_status' in result:
            content += f"任务状态: {result['task_status']}\n"

        if 'completion_tokens' in result:
            content += f"使用Tokens: {result['completion_tokens']}\n"
        
        if 'framespersecond' in result:
            content += f"帧率: {result['framespersecond']}\n"

        if 'resolution' in result:
            content += f"分辨率: {result['resolution']}\n"

        if 'created_at' in result:
            content += f"创建时间: {datetime.utcfromtimestamp(result['created_at'])}\n"

        if 'poll_attempts' in result:
            content += f"轮询次数: {result['poll_attempts']}\n"

        if 'video_url' in result:
            content += f"视频 URL: {result['video_url']}\n"

        self.result_text.insert("1.0", content)

        # 切换到结果标签
        self.preview_notebook.select(2)

    def query_task_status(self):
        """查询任务状态"""
        task_id = simpledialog.askstring("查询任务", "请输入任务 ID:")
        if not task_id:
            return

        thread = threading.Thread(target=self._query_task_thread, args=(task_id, False))
        thread.daemon = True
        thread.start()

    def query_selected_task(self):
        """查询选中的任务状态"""
        selection = self.task_listbox.curselection()
        if not selection:
            messagebox.showinfo("提示", "请先选择一个任务 ID")
            return
        task_id = self.task_listbox.get(selection[0])
        thread = threading.Thread(target=self._query_task_thread, args=(task_id, False))
        thread.daemon = True
        thread.start()

    def add_task_id_to_list(self, task_id: str):
        """将成功创建的任务 ID 添加到结果预览列表"""
        if not task_id:
            return
        existing_ids = self.task_listbox.get(0, tk.END)
        if task_id in existing_ids:
            return
        self.task_listbox.insert(tk.END, task_id)

    def _start_auto_poll_task(self, task_id: str):
        """启动自动轮询任务状态"""
        if self.active_poll_task_id == task_id:
            self.logger.log(f"任务 {task_id} 已在自动轮询中，忽略重复启动。", "INFO")
            return
        self.active_poll_task_id = task_id
        self.poll_attempts.setdefault(task_id, 0)
        thread = threading.Thread(target=self._query_task_thread, args=(task_id, True))
        thread.daemon = True
        thread.start()

    def _query_task_thread(self, task_id: str, auto: bool = False):
        """查询任务状态线程"""
        try:
            self.logger.log(f"开始查询任务状态: {task_id}", "INFO")
            client, model_id = self.get_ark_client()
            self.logger.log("正在调用 Ark 任务状态查询接口...", "INFO")

            task_obj = None
            if hasattr(client.content_generation.tasks, 'get'):
                task_obj = client.content_generation.tasks.get(task_id=task_id)
            elif hasattr(client.content_generation.tasks, 'retrieve'):
                task_obj = client.content_generation.tasks.retrieve(task_id=task_id)
            else:
                raise AttributeError("当前 Ark SDK 客户端不支持任务查询方法")

            status = None
            if isinstance(task_obj, dict):
                status = task_obj.get('status')
            else:
                status = getattr(task_obj, 'status', None)

            self.poll_attempts[task_id] = self.poll_attempts.get(task_id, 0) + 1
            attempts = self.poll_attempts[task_id]

            video_url = self._extract_video_url(task_obj)
            self.logger.log(f"查询结果: {task_obj}", "SUCCESS")
            response_payload = {
                "status": "success",
                "message": "任务状态查询成功",
                "task_id": task_id,
                "raw_response": str(task_obj),
                "poll_attempts": attempts,
                "task_status": status or 'unknown'
            }
            if video_url:
                response_payload["video_url"] = video_url
            self.root.after(0, lambda: self.display_result(response_payload))

            if auto:
                if status and status.lower() == 'succeeded':
                    self.active_poll_task_id = None
                elif status and status.lower() in ['failed', 'expired']:
                    self.active_poll_task_id = None
                    self.logger.log(f"任务 {task_id} 状态: {status}，停止自动轮询。", "WARNING")
                else:
                    self.logger.log(f"任务 {task_id} 当前状态为 {status}，{SeedanceConfig.POLL_INTERVAL_SECONDS} 秒后继续查询。", "INFO")
                    self.root.after(SeedanceConfig.POLL_INTERVAL_SECONDS * 1000, lambda: self._start_auto_poll_task(task_id))

            # 检查是否需要下载和播放
            if status and status.lower() == 'succeeded' and video_url:
                self.root.after(0, lambda: self._confirm_download_if_ready(task_obj, task_id))
        except Exception as e:
            error_msg = str(e)
            self.logger.log(f"查询任务状态失败: {error_msg}", "ERROR")
            
            # 提供更友好的错误消息
            if "404" in error_msg or "ResourceNotFound" in error_msg:
                friendly_msg = f"任务ID '{task_id}' 不存在或已过期，请检查任务ID是否正确。"
            else:
                friendly_msg = f"查询任务失败: {error_msg}"
            
            if not auto:
                self.root.after(0, lambda: messagebox.showerror("错误", friendly_msg))

    def _confirm_download_if_ready(self, task_obj, task_id: str):
        """如果任务已完成，则弹出下载确认窗口"""
        if task_id in self.processed_tasks:
            return
        self.processed_tasks.add(task_id)

        video_url = self._extract_video_url(task_obj)
        if not video_url:
            self.logger.log(f"任务 {task_id} 成功，但未在返回结果中找到视频链接。", "WARNING")
            return

        self.logger.log(f"任务 {task_id} 已生成视频，准备弹出下载确认。", "SUCCESS")
        if messagebox.askyesno("视频已生成", f"任务 {task_id} 已生成视频，是否下载并播放？"):
            try:
                local_path = self._download_video(video_url)
                self.logger.log(f"视频已下载到: {local_path}", "SUCCESS")
                # 播放视频
                os.startfile(local_path)
                self.logger.log("已在默认播放器中打开视频", "SUCCESS")
            except Exception as e:
                self.logger.log(f"下载或播放失败: {e}", "ERROR")
                messagebox.showerror("错误", f"下载或播放失败: {e}")

    def _download_video(self, url: str) -> str:
        """下载视频到临时文件"""
        try:
            self.logger.log(f"开始下载视频: {url}", "INFO")
            response = requests.get(url, stream=True)
            response.raise_for_status()

            with tempfile.NamedTemporaryFile(delete=False, suffix='.mp4') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)

            self.logger.log("视频下载完成", "SUCCESS")
            return f.name
        except Exception as e:
            self.logger.log(f"视频下载失败: {e}", "ERROR")
            raise

    def upload_to_tos(self, file_path: str) -> Optional[str]:
        """上传文件到TOS并返回URL (支持预签名链接以确保API可访问)"""
        try:
            ak = self.tos_ak_entry.get().strip()
            sk = self.tos_sk_entry.get().strip()
            bucket = self.tos_bucket_entry.get().strip()
            endpoint = self.tos_endpoint_entry.get().strip()

            if not ak or not sk or not bucket:
                raise ValueError("请填写TOS AK、SK和Bucket")

            if TOSClientV2 is None:
                raise ImportError("TOS SDK未安装，请运行 pip install 'volcengine-python-sdk[tos]'")

            credentials = Credentials(ak, sk)
            client = TOSClientV2(Region(SeedanceConfig.TOS_REGION), credentials, endpoint)

            file_name = os.path.basename(file_path)
            # 增加随机前缀防止同名覆盖
            key = f"seedance/{int(time.time())}_{file_name}"

            self.logger.log(f"开始上传文件到TOS: {file_path}", "INFO")
            with open(file_path, 'rb') as f:
                client.put_object(bucket, key, f)

            # 为了确保 API 能直接访问，生成一个有效期为 7 天的预签名 URL
            # 如果 Bucket 是公开读的，可以直接用拼接 URL；但为了通用性，推荐使用预签名
            try:
                # 尝试生成预签名 URL (Expires in 7 days)
                url = client.get_presigned_url(
                    bucket=bucket, 
                    key=key, 
                    expires=60 * 60 * 24 * 7, 
                    method='GET'
                )
            except Exception as e:
                self.logger.log(f"生成预签名URL失败，回退到拼接URL: {e}", "WARNING")
                url = f"https://{bucket}.{endpoint.replace('https://', '')}/{key}"

            self.logger.log(f"文件上传成功并获取访问链接: {url}", "SUCCESS")
            return url
        except Exception as e:
            self.logger.log(f"TOS上传失败: {e}", "ERROR")
            messagebox.showerror("上传失败", f"TOS上传失败: {e}")
            return None

    def _extract_video_url(self, task_obj) -> Optional[str]:
        """从任务查询结果中提取视频下载链接"""
        if isinstance(task_obj, dict):
            content = task_obj.get('content') or {}
        else:
            content = getattr(task_obj, 'content', None)

        if isinstance(content, dict):
            return (
                content.get('video_url')
                or content.get('videoUrl')
                or content.get('videoURL')
                or content.get('file_url')
                or content.get('fileUrl')
                or content.get('fileURL')
            )

        if content is not None:
            return (
                getattr(content, 'video_url', None)
                or getattr(content, 'videoUrl', None)
                or getattr(content, 'videoURL', None)
                or getattr(content, 'file_url', None)
                or getattr(content, 'fileUrl', None)
                or getattr(content, 'fileURL', None)
            )

        return None


def main():
    """主函数"""
    root = tk.Tk()
    app = SeedanceGUI(root)
    root.mainloop()


if __name__ == '__main__':
    main()

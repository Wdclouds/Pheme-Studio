"""Pheme-Studio 后端全局配置。

设计原则（对应 SPEC 第 1 节 BYOK 红线）：
- 本文件只读取 **可选** 的环境变量，任何一项缺失都不会导致启动失败；
- 这里定义的 LLM 凭据仅是「本地开发时的回退值」，前端每次请求透传的
  ``settings.llm_*`` 永远优先；
- 绝不把密钥写进代码，密钥只可能来自 ``.env``（已被 .gitignore 忽略）或请求体。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

# backend/ 与仓库根目录；.env 允许放在任意一处，根目录优先。
BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent

load_dotenv(PROJECT_ROOT / ".env")
load_dotenv(BASE_DIR / ".env")

APP_NAME = "Pheme-Studio"
APP_VERSION = "0.1.0"

# Vite 开发/预览端口 + Tauri v2 的 WebView 来源。桌面端打包后页面来源是
# ``tauri://localhost``（macOS/Linux）或 ``https://tauri.localhost``（Windows）。
_DEFAULT_CORS_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    # Vite 在 5173 被占用时会顺序尝试后续端口；放开这一小段，
    # 避免「端口漂移 → Origin 变化 → 被 CORS 挡住」这种只在前端看得见的故障。
    *(f"http://localhost:{port}" for port in range(5273, 5283)),
    *(f"http://127.0.0.1:{port}" for port in range(5273, 5283)),
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
)


def _env_str(name: str, default: str = "") -> str:
    """读取字符串环境变量，空白值视同未设置。"""
    value = os.getenv(name, default)
    return value.strip() if isinstance(value, str) else default


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env_str(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env_str(name, str(default)))
    except ValueError:
        return default


def _resolve_dir(raw: str, default: str) -> Path:
    """相对路径按 backend/ 解析，绝对路径原样使用。"""
    path = Path(raw or default)
    return path if path.is_absolute() else (BASE_DIR / path)


@dataclass(frozen=True)
class Settings:
    """不可变配置快照，进程内通过 :func:`get_settings` 单例获取。"""

    host: str = field(default_factory=lambda: _env_str("PHEME_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: _env_int("PHEME_PORT", 8000))

    # LLM 回退配置（BYOK 未提供时使用）
    llm_base_url: str = field(default_factory=lambda: _env_str("PHEME_LLM_BASE_URL"))
    llm_api_key: str = field(default_factory=lambda: _env_str("PHEME_LLM_API_KEY"))
    llm_model: str = field(default_factory=lambda: _env_str("PHEME_LLM_MODEL", "deepseek-flash"))
    llm_timeout: float = field(default_factory=lambda: _env_float("PHEME_LLM_TIMEOUT", 90.0))
    llm_max_retries: int = field(default_factory=lambda: _env_int("PHEME_LLM_MAX_RETRIES", 1))

    # 生图配置（Phase 3 使用，Phase 1 仅透传）
    image_base_url: str = field(default_factory=lambda: _env_str("PHEME_IMAGE_BASE_URL"))
    image_api_key: str = field(default_factory=lambda: _env_str("PHEME_IMAGE_API_KEY"))
    image_model: str = field(default_factory=lambda: _env_str("PHEME_IMAGE_MODEL"))

    # 产物与导出目录
    assets_dir: Path = field(
        default_factory=lambda: _resolve_dir(_env_str("PHEME_ASSETS_DIR", "outputs/assets"), "outputs/assets")
    )
    export_dir: Path = field(
        default_factory=lambda: _resolve_dir(_env_str("PHEME_EXPORT_DIR", "outputs/exports"), "outputs/exports")
    )
    # 上传文档解析后的纯文本（{doc_id}.json），与产物一样纳入定期清理
    uploads_dir: Path = field(
        default_factory=lambda: _resolve_dir(_env_str("PHEME_UPLOADS_DIR", "outputs/uploads"), "outputs/uploads")
    )

    # CORS：内置来源 + 环境变量追加
    cors_origins: list[str] = field(
        default_factory=lambda: _build_cors_origins(_env_str("PHEME_CORS_ORIGINS"))
    )

    # 事件节奏倍率（1.0 = 默认；值越大流式输出越快）。
    # 环境变量名 PHEME_DEMO_SPEED 是历史遗留，Demo 模式已经删掉了，它现在只调速度。
    demo_speed: float = field(default_factory=lambda: _env_float("PHEME_DEMO_SPEED", 1.0))

    @property
    def has_env_credentials(self) -> bool:
        """``.env`` 中是否提供了可用的 API Key（只回退，不代替 BYOK）。"""
        return bool(self.llm_api_key)

    def ensure_dirs(self) -> None:
        """启动时创建产物目录；已存在则无副作用。"""
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self.export_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)


def _build_cors_origins(raw: str) -> list[str]:
    origins = list(_DEFAULT_CORS_ORIGINS)
    for item in raw.split(","):
        origin = item.strip()
        if origin and origin not in origins:
            origins.append(origin)
    return origins


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """进程级单例，读取一次环境变量。"""
    return Settings()

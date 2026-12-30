from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path


def get_app_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_resource_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


BASE_DIR = get_app_base_dir()
RESOURCE_DIR = get_resource_dir()
DATA_DIR = BASE_DIR / "data"
CACHE_DIR = BASE_DIR / "cache"
ICON_CACHE_DIR = CACHE_DIR / "icons"
SETTINGS_PATH = DATA_DIR / "settings.json"
SNAPSHOT_PATH = CACHE_DIR / "last_snapshot.json"

APP_NAME = "JCC Assistant"
APP_VERSION = "1.1.0"
APP_AUTHOR = "yvesory"
APP_REPO_URL = "https://github.com/yvesory/jcc-assistant"

TARGET_PROCESS_NAME = "jkchess_hd"
TARGET_WINDOW_CLASS = "UnityWndClass"

STAGES = ("2-1", "3-2", "4-2")

BASE_COMPONENT_NAMES = frozenset({
    "暴风大剑",
    "反曲之弓",
    "无用大棒",
    "女神之泪",
    "锁子甲",
    "负极斗篷",
    "巨人腰带",
    "拳套",
    "金铲铲",
    "金锅锅",
})

# 光明装备类强化符文判定：精确集合 + 关键词双保险
RADIANT_HEX_EXACT = frozenset({
    "光明圣物",
    "顶尖构筑",
    "潘朵拉的装备 III",
    "奢侈品订购",
    "稀有珍藏",
    "一，二，五！",
    "金蛋",
    "混沌召唤",
    "潘多拉的装备 III",
    "一二五",
})

RADIANT_HEX_KEYWORDS = ("光明", "圣光", "重构", "神圣")


def normalize_match_text(text: str) -> str:
    """规范化用于匹配的名称（去空白、统一加号与罗马数字、统一朵/多等常见 OCR 异体）。"""
    if not text:
        return ""
    s = text.strip()
    replacements = {
        " ": "",
        "\u3000": "",
        "\t": "",
        "Ⅰ": "I",
        "Ⅱ": "II",
        "Ⅲ": "III",
        "＋": "+",
        "·": "",
        "•": "",
        "・": "",
        "：": ":",
        "，": ",",
        "！": "!",
        "朵": "多",
    }
    for old, new in replacements.items():
        s = s.replace(old, new)
    return s.lower()


_NORM_RADIANT_HEX_EXACT = frozenset(normalize_match_text(n) for n in RADIANT_HEX_EXACT)


def is_radiant_hex(hex_name: str) -> bool:
    """判断强化符文是否属于光明装备类。"""
    if not hex_name:
        return False
    norm = normalize_match_text(hex_name)
    if norm in _NORM_RADIANT_HEX_EXACT:
        return True
    return any(kw in hex_name for kw in RADIANT_HEX_KEYWORDS)


def format_short_hero_name(name: str, max_len: int = 4) -> str:
    """用于头像下方紧凑展示的棋子简称。"""
    clean = name.replace("·", "").strip()
    aliases = {
        "烈娜塔戈拉斯克": "烈娜塔",
        "努努和威朗普": "努努",
        "黑默丁格": "大头",
        "莫德凯撒": "铁男",
        "奥瑞利安索尔": "龙王",
        "崔斯特": "卡牌",
        "普朗克": "船长",
        "伊泽瑞尔": "EZ",
        "厄运小姐": "女枪",
        "卡西奥佩娅": "蛇女",
        "沃里克": "狼人",
        "布里茨": "机器人",
        "萨勒芬妮": "萨勒芬妮",
        "阿利斯塔": "牛头",
        "卡蜜尔": "青钢影",
        "阿卡丽": "阿卡丽",
        "布兰德": "火男",
        "蕾欧娜": "日女",
        "卡特琳娜": "卡特",
        "嘉文四世": "皇子",
        "雷克塞": "挖掘机",
        "斯维因": "乌鸦",
        "赫卡里姆": "人马",
    }
    if clean in aliases:
        return aliases[clean]
    if "·" in name:
        first = name.split("·", 1)[0].strip()
        if len(first) <= max_len:
            return first
    if len(clean) > max_len:
        return clean[:max_len]
    return clean


def format_short_equip_name(name: str) -> str:
    """去掉光明版前缀后简洁展示装备名。"""
    if name.startswith("光明版"):
        return "光明" + name[3:]
    return name


@dataclass
class FilterConfig:
    """可持久化且可在 UI 中微调的双门槛过滤配置。"""

    comp_min_pick_rate: float = 0.15       # /comp 接口 pickRate，如 0.87 表示每局 0.87 家
    comp_min_samples: int = 50             # 阵容最小对局数
    hex_min_play_rate: float = 1.5         # 单阶段海克斯 playRate（百分比值，1.5 表示 1.5%）
    hex_min_samples: int = 15              # 单阶段海克斯最小对局数
    hero3_min_play_rate: float = 1.5       # 英雄三神装 playRate（百分比值）
    hero3_min_samples: int = 15            # 英雄三神装最小对局数
    hero1_fallback_play_rate: float = 2.5  # 挂件单件兜底 playRate（百分比值）
    hero1_fallback_samples: int = 15       # 挂件单件兜底最小对局数
    special_min_play_rate: float = 0.8     # 光明武器/神器阵容内 playRate（百分比值）
    special_min_samples: int = 8           # 光明武器/神器阵容内最小对局数
    special_holder_min_samples: int = 8    # 最适配棋子最小持有局数（避免 3 局极端小样本误导）
    keep_drawer_open_on_select: bool = False
    only_show_when_game_running: bool = False
    top_n: int = 10

    def scaled_for_version_games(self, total_games: int) -> "FilterConfig":
        """新补丁刚上线总局数 < 3000 时，按比例温和缩放保底局数避免无数据。"""
        if total_games <= 0 or total_games >= 3000:
            return self
        scale = max(0.25, total_games / 15000.0)
        return FilterConfig(
            comp_min_pick_rate=self.comp_min_pick_rate,
            comp_min_samples=max(10, int(round(self.comp_min_samples * scale))),
            hex_min_play_rate=self.hex_min_play_rate,
            hex_min_samples=max(5, int(round(self.hex_min_samples * scale))),
            hero3_min_play_rate=self.hero3_min_play_rate,
            hero3_min_samples=max(5, int(round(self.hero3_min_samples * scale))),
            hero1_fallback_play_rate=self.hero1_fallback_play_rate,
            hero1_fallback_samples=max(5, int(round(self.hero1_fallback_samples * scale))),
            special_min_play_rate=self.special_min_play_rate,
            special_min_samples=max(3, int(round(self.special_min_samples * scale))),
            special_holder_min_samples=max(2, int(round(self.special_holder_min_samples * scale))),
            keep_drawer_open_on_select=self.keep_drawer_open_on_select,
            only_show_when_game_running=self.only_show_when_game_running,
            top_n=self.top_n,
        )

    @classmethod
    def load(cls) -> "FilterConfig":
        if SETTINGS_PATH.exists():
            try:
                raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
                valid = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
                return cls(**valid)
            except Exception:
                pass
        return cls()

    def save(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        SETTINGS_PATH.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

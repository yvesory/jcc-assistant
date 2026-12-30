from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple


@dataclass
class ItemStat:
    equip_id: int
    name: str
    picture: str
    equip_type: str = "成型装备"
    avg_placement: float = 9.0
    sample_count: int = 0
    play_rate: float = 0.0
    top4_rate: float = 0.0


@dataclass
class HeroBuild:
    hero_id: str
    name: str
    short_name: str
    picture: str
    price: int = 1
    star_num: int = 2
    is_carry: bool = False
    is_sub_carry: bool = False
    is_core: bool = False
    items: List[ItemStat] = field(default_factory=list)
    build_mode: str = "empty"  # "core_3item" | "single_fallback" | "empty"
    combo_avg_placement: Optional[float] = None
    combo_sample_count: int = 0
    combo_play_rate: float = 0.0


@dataclass
class HexStageStat:
    hex_id: int
    name: str
    stage: str  # "2-1" | "3-2" | "4-2" | "all"
    comp_id: str
    comp_name: str
    comp_avg_placement: float
    avg_placement: float
    sample_count: int
    play_rate: float
    top4_rate: float
    is_low_sample: bool = False
    icon: str = ""


@dataclass
class SpecialEquipRec:
    equip_id: int
    name: str
    equip_type: str  # "光明武器" | "神器装备"
    picture: str
    comp_id: str
    comp_name: str
    avg_placement: float
    sample_count: int
    play_rate: float
    top4_rate: float
    is_low_sample: bool = False
    best_hero_id: str = ""
    best_hero_name: str = ""
    best_hero_short: str = ""
    best_hero_avg: Optional[float] = None
    best_hero_samples: int = 0
    best_hero_low_sample: bool = False


@dataclass
class GlobalHexStat:
    hex_id: int
    name: str
    stage: str  # "2-1" | "3-2" | "4-2" | "all"
    avg_placement: float
    sample_count: int
    play_rate: float
    top4_rate: float
    top_rate: float = 0.0


@dataclass
class CompDetail:
    comp_id: str
    name: str
    tier: str
    rank: int
    avg_placement: float
    pick_rate: float
    top4_rate: float
    top_rate: float
    sample_count: int
    heroes: List[HeroBuild] = field(default_factory=list)
    # stage -> hex_name -> HexStageStat
    hex_stats_by_stage: Dict[str, Dict[str, HexStageStat]] = field(default_factory=dict)
    # hex_name -> HexStageStat (aggregated fallback when stage unknown)
    hex_stats_all: Dict[str, HexStageStat] = field(default_factory=dict)
    # 光明武器推荐列表（按 avg_placement 升序）
    radiant_recs: List[SpecialEquipRec] = field(default_factory=list)
    radiant_by_name: Dict[str, SpecialEquipRec] = field(default_factory=dict)
    # 神器推荐列表（按 avg_placement 升序）
    artifact_recs: List[SpecialEquipRec] = field(default_factory=list)
    artifact_by_name: Dict[str, SpecialEquipRec] = field(default_factory=dict)


@dataclass
class DataBundle:
    set_id: str
    game_version: str
    total_games: int
    fetched_at: str
    comps: List[CompDetail]
    comps_by_id: Dict[str, CompDetail]
    # 全局字典：供 OCR 匹配
    all_hex_names: List[str]
    all_artifact_names: List[str]
    all_radiant_names: List[str]
    equip_type_by_id: Dict[int, str]
    # 分阶段全局最适阵容索引：stage -> hex_name -> HexStageStat（仅含达标记录）
    best_hex_by_stage: Dict[str, Dict[str, HexStageStat]]
    best_hex_all: Dict[str, HexStageStat]
    # 神器与光明武器在 Top 10 中最优的阵容推荐（未选阵容时兜底）
    best_artifact_global: Dict[str, SpecialEquipRec]
    best_radiant_global: Dict[str, SpecialEquipRec]
    # 海克斯本身全服排名（来自 /hex 页面，零额外请求）
    global_hex_by_stage: Dict[str, Dict[str, GlobalHexStat]] = field(default_factory=dict)
    global_hex_all: Dict[str, GlobalHexStat] = field(default_factory=dict)
    # 全量采集到的阵容（供实时搜索与选定任意冷门阵容）
    all_comps: List[CompDetail] = field(default_factory=list)
    all_comps_by_id: Dict[str, CompDetail] = field(default_factory=dict)
    # 统计信息（供验收与状态展示）
    raw_hex_stage_rows: int = 0
    filtered_hex_stage_rows: int = 0
    dropped_low_sample_hex_examples: List[Tuple[str, str, str, int, float]] = field(default_factory=list)
    fetch_duration_sec: float = 0.0
    from_cache: bool = False
    skipped_sync: bool = False
    fetched_date: str = ""
    relaxed_comp_filter: bool = False
    icon_urls: Set[str] = field(default_factory=set)

    def get_best_hex(self, hex_name: str, stage: Optional[str]) -> Optional[HexStageStat]:
        if stage and stage in self.best_hex_by_stage:
            hit = self.best_hex_by_stage[stage].get(hex_name)
            if hit:
                return hit
        # 阶段未识别或该阶段暂无达标数据时，不悄悄用别的阶段冒充，返回全阶段仅作 fallback 标明
        return self.best_hex_all.get(hex_name)

    def get_comp_hex(self, comp_id: str, hex_name: str, stage: Optional[str]) -> Optional[HexStageStat]:
        comp = self.all_comps_by_id.get(comp_id) or self.comps_by_id.get(comp_id)
        if not comp:
            return None
        if stage and stage in comp.hex_stats_by_stage:
            hit = comp.hex_stats_by_stage[stage].get(hex_name)
            if hit:
                return hit
        if not stage:
            return comp.hex_stats_all.get(hex_name)
        return None

    def get_global_hex(self, hex_name: str, stage: Optional[str]) -> Optional[GlobalHexStat]:
        """获取海克斯本身全服分阶段排名；单阶段样本不足 15 局或未识别阶段时回退全阶段。"""
        if stage and stage in self.global_hex_by_stage:
            hit = self.global_hex_by_stage[stage].get(hex_name)
            if hit and hit.sample_count >= 15:
                return hit
        return self.global_hex_all.get(hex_name)


@dataclass
class DetectedCard:
    category: str  # "HEXTECH" | "ARTIFACT" | "RADIANT_ARMORY"
    name: str
    score: float
    rx: float  # 归一化中心 X [0..1]
    ry: float  # 归一化标题中心 Y [0..1]
    rw: float  # 归一化宽
    rh: float  # 归一化高


@dataclass
class RecognitionState:
    mode: str = "IDLE"  # "IDLE" | "HEXTECH" | "ARTIFACT" | "RADIANT_ARMORY"
    stage: Optional[str] = None  # "2-1" | "3-2" | "4-2" | None
    raw_stage: Optional[str] = None
    cards: List[DetectedCard] = field(default_factory=list)
    timestamp: float = 0.0

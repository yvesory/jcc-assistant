from __future__ import annotations

import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Callable, Dict, List, Optional, Set, Tuple

import requests
from requests.adapters import HTTPAdapter

from src.config import (
    BASE_COMPONENT_NAMES,
    ICON_CACHE_DIR,
    SNAPSHOT_PATH,
    STAGES,
    FilterConfig,
    format_short_hero_name,
)
from src.models import (
    CompDetail,
    DataBundle,
    GlobalHexStat,
    HeroBuild,
    HexStageStat,
    ItemStat,
    SpecialEquipRec,
)

BASE_URL = "https://www.dataj.cc"
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9",
}

EXCLUDED_FROM_REGULAR_BUILD = frozenset({"基础装备", "光明武器", "神器装备"})


def icon_cache_path(url: str):
    digest = hashlib.md5(url.encode("utf-8")).hexdigest()
    ext = ".png"
    lower = url.lower()
    if lower.endswith(".jpg") or lower.endswith(".jpeg"):
        ext = ".jpg"
    elif lower.endswith(".webp"):
        ext = ".webp"
    return ICON_CACHE_DIR / f"{digest}{ext}"


def infer_equip_type(equip_id: int, equip_name: str, equip_type_by_id: Dict[int, str]) -> str:
    known = equip_type_by_id.get(int(equip_id))
    if known:
        return known
    if equip_name.startswith("光明版"):
        return "光明武器"
    if equip_name in BASE_COMPONENT_NAMES:
        return "基础装备"
    if "纹章" in equip_name:
        return "转职纹章"
    return "成型装备"


_SESSION = requests.Session()
_SESSION.headers.update(DEFAULT_HEADERS)
_ADAPTER = HTTPAdapter(pool_connections=24, pool_maxsize=24)
_SESSION.mount("https://", _ADAPTER)
_SESSION.mount("http://", _ADAPTER)


def _norm_hero_name(name: str) -> str:
    return (name or "").replace("·", "").replace("•", "").replace(" ", "").strip().lower()


def _get_json(url: str, timeout: float = 12.0, retries: int = 2) -> dict:
    last_err: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            r = _SESSION.get(url, timeout=timeout)
            r.raise_for_status()
            return r.json()
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(0.3 * (attempt + 1))
    raise RuntimeError(f"请求失败: {url} -> {last_err}")


def _get_text(url: str, timeout: float = 15.0, retries: int = 2) -> str:
    last_err: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            r = _SESSION.get(url, timeout=timeout)
            r.raise_for_status()
            return r.text
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(0.3 * (attempt + 1))
    raise RuntimeError(f"请求页面失败: {url} -> {last_err}")


def _parse_version_and_set(comp_html: str) -> Tuple[str, str, int]:
    set_match = re.search(r'setId["\\:]+(\d+)', comp_html)
    set_id = set_match.group(1) if set_match else "19"

    ver_match = re.search(
        r'id="game-version-filter".*?版本</span>\s*([0-9]+\.[0-9a-zA-Z._-]+)（([\d,]+)\s*局）',
        comp_html,
        re.S,
    )
    if ver_match:
        version = ver_match.group(1).strip()
        total_games = int(ver_match.group(2).replace(",", ""))
        return set_id, version, total_games

    fallback = re.search(r'([0-9]+\.[0-9a-zA-Z._-]+)（([\d,]+)\s*局）', comp_html)
    if fallback:
        return set_id, fallback.group(1).strip(), int(fallback.group(2).replace(",", ""))

    return set_id, "19.2d", 15000


def _parse_hero_dict(*html_texts: str) -> Dict[str, Dict[str, str]]:
    hero_dict: Dict[str, Dict[str, str]] = {}
    pat = re.compile(r'\\"heroId\\":(\d+),\\"name\\":\\"([^"\\]+)\\",\\"picture\\":\\"([^"\\]+)\\"')
    for text in html_texts:
        for hid, name, pic in pat.findall(text):
            if hid not in hero_dict:
                hero_dict[hid] = {"name": name, "picture": pic}
    return hero_dict


def _parse_hex_names(hex_html: str) -> List[str]:
    names = set(re.findall(r'\\"hexId\\":\d+,\\"name\\":\\"([^"\\]+)\\"', hex_html))
    return sorted(names)


def _parse_global_hexes(hex_html: str) -> List[dict]:
    """从 /hex 页面 HTML 的 __next_f payload 中直接解析全部强化符文全服分阶段统计（零额外请求）。"""
    pat = re.compile(r'\{\\"hexId\\":\d+,\\"name\\":\\"[^"\\]+\\".*?\\"roundStats\\":\[.*?\]\}')
    parsed: List[dict] = []
    seen_ids: Set[int] = set()
    for m in pat.findall(hex_html):
        try:
            obj = json.loads(m.replace('\\"', '"').replace('\\\\', '\\'))
            hid = int(obj.get("hexId") or 0)
            if hid and hid not in seen_ids and obj.get("name"):
                seen_ids.add(hid)
                parsed.append(obj)
        except Exception:
            continue
    return parsed


def _select_top_comps(raw_comps: List[dict], cfg: FilterConfig) -> Tuple[List[dict], bool]:
    top_n = max(1, int(cfg.top_n))
    primary = [
        c for c in raw_comps
        if float(c.get("pickRate") or 0.0) >= cfg.comp_min_pick_rate
        and int(c.get("sampleCount") or 0) >= cfg.comp_min_samples
        and c.get("avgPlacement") is not None
    ]
    primary.sort(key=lambda x: (float(x["avgPlacement"]), -int(x.get("sampleCount") or 0)))
    if len(primary) >= top_n:
        return primary[:top_n], False

    # 阶梯放宽确保凑满 Top 10
    relaxed_tiers = [
        (max(0.05, cfg.comp_min_pick_rate * 0.35), max(15, int(cfg.comp_min_samples * 0.6))),
        (0.01, max(5, int(cfg.comp_min_samples * 0.25))),
        (0.0, 1),
    ]
    chosen_ids = {str(c["compId"]) for c in primary}
    merged = list(primary)
    for pr_min, sc_min in relaxed_tiers:
        if len(merged) >= top_n:
            break
        candidates = [
            c for c in raw_comps
            if str(c["compId"]) not in chosen_ids
            and float(c.get("pickRate") or 0.0) >= pr_min
            and int(c.get("sampleCount") or 0) >= sc_min
            and c.get("avgPlacement") is not None
        ]
        candidates.sort(key=lambda x: (float(x["avgPlacement"]), -int(x.get("sampleCount") or 0)))
        for c in candidates:
            merged.append(c)
            chosen_ids.add(str(c["compId"]))
            if len(merged) >= top_n:
                break
    merged.sort(key=lambda x: (float(x["avgPlacement"]), -int(x.get("sampleCount") or 0)))
    return merged[:top_n], True


def _build_hero_equipment(
    hero_raw: dict,
    hero_dict: Dict[str, Dict[str, str]],
    hero_payload: dict,
    equip_type_by_id: Dict[int, str],
    cfg: FilterConfig,
) -> Tuple[HeroBuild, Dict[int, Tuple[float, int]]]:
    """根据已锁定的方案 1（三神装达标按单件排名排序；挂件不足则单件自动补齐）计算英雄三件套。"""
    hid = str(hero_raw["heroId"])
    info = hero_dict.get(hid, {})
    display_name = info.get("name") or hero_raw.get("heroName") or hid
    picture = info.get("picture") or ""

    single_by_id: Dict[int, ItemStat] = {}
    hero_equip_lookup: Dict[int, Tuple[float, int]] = {}
    for row in hero_payload.get("heroEquips") or []:
        eids = row.get("equipIds") or []
        eqs = row.get("equips") or []
        if len(eids) != 1 or not eqs:
            continue
        eid = int(eids[0])
        eq0 = eqs[0]
        ename = eq0.get("name") or ""
        epic = eq0.get("picture") or ""
        etype = infer_equip_type(eid, ename, equip_type_by_id)
        avg_p = float(row.get("avgPlacement") or 9.0)
        sc = int(row.get("sampleCount") or 0)
        pr = float(row.get("playRate") or 0.0)
        t4 = float(row.get("top4Rate") or 0.0)
        single_by_id[eid] = ItemStat(
            equip_id=eid,
            name=ename,
            picture=epic,
            equip_type=etype,
            avg_placement=avg_p,
            sample_count=sc,
            play_rate=pr,
            top4_rate=t4,
        )
        if sc > 0:
            hero_equip_lookup[eid] = (avg_p, sc)

    # 1. 核心神装路径：排除基础/光明/神器，筛选 playRate>=1.5% 且 sampleCount>=15，取 avgPlacement 最小
    valid_3 = []
    for row in hero_payload.get("hero3Equips") or []:
        eids = [int(x) for x in (row.get("equipIds") or [])]
        eqs = row.get("equips") or []
        if len(eids) != 3 or len(eqs) != 3:
            continue
        sc = int(row.get("sampleCount") or 0)
        pr = float(row.get("playRate") or 0.0)
        if pr < cfg.hero3_min_play_rate or sc < cfg.hero3_min_samples:
            continue
        if any(
            infer_equip_type(int(eqs[i]["id"]), eqs[i].get("name", ""), equip_type_by_id)
            in EXCLUDED_FROM_REGULAR_BUILD
            for i in range(3)
        ):
            continue
        avg_p = float(row.get("avgPlacement") or 9.0)
        valid_3.append((avg_p, -sc, row))

    items: List[ItemStat] = []
    build_mode = "empty"
    combo_avg: Optional[float] = None
    combo_sc = 0
    combo_pr = 0.0

    if valid_3:
        valid_3.sort(key=lambda t: (t[0], t[1]))
        best_avg, _, best_row = valid_3[0]
        combo_avg = best_avg
        combo_sc = int(best_row.get("sampleCount") or 0)
        combo_pr = float(best_row.get("playRate") or 0.0)
        combo_items: List[ItemStat] = []
        for eq in best_row["equips"]:
            eid = int(eq["id"])
            st = single_by_id.get(eid)
            if st is None:
                st = ItemStat(
                    equip_id=eid,
                    name=eq.get("name") or "",
                    picture=eq.get("picture") or "",
                    equip_type=infer_equip_type(eid, eq.get("name") or "", equip_type_by_id),
                    avg_placement=9.0,
                )
            combo_items.append(st)
        # 按该英雄单件装备平均排名升序排序（保留相同装备稳定顺序）
        combo_items.sort(key=lambda it: (it.avg_placement, -it.sample_count))
        items = combo_items
        build_mode = "core_3item"
    else:
        # 2. 方案 1：挂件单件自动补齐（常规成装/转职纹章，排除基础/光明/神器）
        regular_singles = [
            it for it in single_by_id.values()
            if it.equip_type not in EXCLUDED_FROM_REGULAR_BUILD
        ]
        # 优先：playRate>=2.5% 且 sampleCount>=15
        tier1 = [
            it for it in regular_singles
            if it.play_rate >= cfg.hero1_fallback_play_rate and it.sample_count >= cfg.hero1_fallback_samples
        ]
        tier1.sort(key=lambda it: (it.avg_placement, -it.sample_count))
        chosen: List[ItemStat] = tier1[:3]
        chosen_ids = {it.equip_id for it in chosen}

        if len(chosen) < 3:
            # 放宽至 sampleCount >= 8
            min_s2 = max(4, min(8, cfg.hero1_fallback_samples))
            tier2 = [
                it for it in regular_singles
                if it.equip_id not in chosen_ids and it.sample_count >= min_s2
            ]
            tier2.sort(key=lambda it: (it.avg_placement, -it.sample_count))
            for it in tier2:
                chosen.append(it)
                chosen_ids.add(it.equip_id)
                if len(chosen) >= 3:
                    break

        if len(chosen) < 3:
            # 仍不足 3 件时取样本最高的常规成装补足
            tier3 = [it for it in regular_singles if it.equip_id not in chosen_ids]
            tier3.sort(key=lambda it: (-it.sample_count, it.avg_placement))
            for it in tier3:
                chosen.append(it)
                chosen_ids.add(it.equip_id)
                if len(chosen) >= 3:
                    break

        if chosen:
            chosen.sort(key=lambda it: (it.avg_placement, -it.sample_count))
            items = chosen
            build_mode = "single_fallback"

    hb = HeroBuild(
        hero_id=hid,
        name=display_name,
        short_name=format_short_hero_name(display_name),
        picture=picture,
        price=int(hero_raw.get("price") or 1),
        star_num=int(hero_raw.get("heroStarNum") or 2),
        is_carry=bool(hero_raw.get("isCarry")),
        is_sub_carry=bool(hero_raw.get("isSubCarry")),
        is_core=bool(hero_raw.get("isCore")),
        items=items,
        build_mode=build_mode,
        combo_avg_placement=combo_avg,
        combo_sample_count=combo_sc,
        combo_play_rate=combo_pr,
    )
    return hb, hero_equip_lookup


def _pick_best_holder(
    equip_id: int,
    hero_lookup_map: Dict[str, Tuple[str, str, Dict[int, Tuple[float, int]]]],
    min_samples: int,
) -> Tuple[str, str, str, Optional[float], int, bool]:
    """从该阵容各英雄的 heroEquips 中选出持有该装备平均排名最优的棋子。"""
    qualified = []
    fallback = []
    for hid, (hname, hshort, eq_map) in hero_lookup_map.items():
        if equip_id not in eq_map:
            continue
        avg_p, sc = eq_map[equip_id]
        row = (avg_p, -sc, hid, hname, hshort, sc)
        if sc >= min_samples:
            qualified.append(row)
        elif sc >= 1:
            fallback.append(row)

    if qualified:
        qualified.sort(key=lambda r: (r[0], r[1]))
        avg_p, _, hid, hname, hshort, sc = qualified[0]
        return hid, hname, hshort, avg_p, sc, False
    if fallback:
        fallback.sort(key=lambda r: (r[1], r[0]))
        avg_p, _, hid, hname, hshort, sc = fallback[0]
        return hid, hname, hshort, avg_p, sc, True
    return "", "", "", None, 0, False


def _save_snapshot(raw_snapshot: dict) -> None:
    try:
        SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT_PATH.write_text(json.dumps(raw_snapshot, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _load_snapshot() -> Optional[dict]:
    if not SNAPSHOT_PATH.exists():
        return None
    try:
        return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def _build_bundle_from_raw(
    raw: dict,
    cfg: FilterConfig,
    fetch_duration: float,
    from_cache: bool,
    skipped_sync: bool = False,
) -> DataBundle:
    set_id = str(raw["set_id"])
    game_version = str(raw["game_version"])
    total_games = int(raw["total_games"])
    effective_cfg = cfg.scaled_for_version_games(total_games)

    hero_dict: Dict[str, Dict[str, str]] = raw["hero_dict"]
    all_hex_names: List[str] = raw["all_hex_names"]
    top_comps_raw: List[dict] = raw["top_comps_raw"]
    comp_equips_raw: Dict[str, List[dict]] = raw["comp_equips_raw"]
    comp_hexes_raw: Dict[str, List[dict]] = raw["comp_hexes_raw"]
    hero_equips_raw: Dict[str, Dict[str, dict]] = raw["hero_equips_raw"]
    equip_heroes_extra: Dict[str, List[dict]] = raw.get("equip_heroes_extra", {})
    relaxed = bool(raw.get("relaxed_comp_filter", False))
    top_comp_ids = {str(x) for x in (raw.get("top_comp_ids") or [])}

    # 1. 全局装备类型字典 & 海克斯本身全服分阶段排名
    global_hex_by_stage: Dict[str, Dict[str, GlobalHexStat]] = {st: {} for st in STAGES}
    global_hex_all: Dict[str, GlobalHexStat] = {}
    for gh in raw.get("global_hexes_raw") or []:
        gname = (gh.get("name") or "").strip()
        ghid = int(gh.get("hexId") or 0)
        if not gname:
            continue
        all_sc = int(gh.get("sampleCount") or 0)
        if all_sc > 0:
            global_hex_all[gname] = GlobalHexStat(
                hex_id=ghid,
                name=gname,
                stage="all",
                avg_placement=float(gh.get("avgPlacement") or 9.0),
                sample_count=all_sc,
                play_rate=float(gh.get("playRate") or 0.0),
                top4_rate=float(gh.get("top4Rate") or 0.0),
                top_rate=float(gh.get("topRate") or 0.0),
            )
        for rs in gh.get("roundStats") or []:
            st_label = rs.get("roundLabel")
            if st_label not in STAGES:
                continue
            sc = int(rs.get("sampleCount") or 0)
            if sc <= 0:
                continue
            global_hex_by_stage[st_label][gname] = GlobalHexStat(
                hex_id=ghid,
                name=gname,
                stage=st_label,
                avg_placement=float(rs.get("avgPlacement") or 9.0),
                sample_count=sc,
                play_rate=float(rs.get("playRate") or 0.0),
                top4_rate=float(rs.get("top4Rate") or 0.0),
                top_rate=float(rs.get("topRate") or 0.0),
            )

    equip_type_by_id: Dict[int, str] = {}
    artifact_names_set: Set[str] = set()
    radiant_names_set: Set[str] = set()
    for eq_list in comp_equips_raw.values():
        for eq in eq_list:
            eid = int(eq["equipId"])
            etype = eq.get("type") or "成型装备"
            ename = eq.get("name") or ""
            equip_type_by_id[eid] = etype
            if etype == "神器装备" and ename:
                artifact_names_set.add(ename)
            elif etype == "光明武器" and ename:
                radiant_names_set.add(ename)

    all_comps: List[CompDetail] = []
    all_comps_by_id: Dict[str, CompDetail] = {}
    comps: List[CompDetail] = []
    comps_by_id: Dict[str, CompDetail] = {}
    best_hex_by_stage: Dict[str, Dict[str, HexStageStat]] = {st: {} for st in STAGES}
    best_hex_all: Dict[str, HexStageStat] = {}
    best_artifact_global: Dict[str, SpecialEquipRec] = {}
    best_radiant_global: Dict[str, SpecialEquipRec] = {}
    icon_urls: Set[str] = set()

    raw_hex_stage_rows = 0
    filtered_hex_stage_rows = 0
    dropped_examples: List[Tuple[str, str, str, int, float]] = []

    # 若快照未显式记录 top_comp_ids，默认按当前配置重新筛选 Top 10
    if not top_comp_ids:
        picked, _ = _select_top_comps(top_comps_raw, effective_cfg)
        top_comp_ids = {str(c["compId"]) for c in picked}

    for rank_idx, comp_raw in enumerate(top_comps_raw, start=1):
        cid = str(comp_raw["compId"])
        cname = comp_raw.get("name") or cid
        c_avg = float(comp_raw.get("avgPlacement") or 9.0)
        is_in_top_pool = cid in top_comp_ids

        # 2. 英雄与最优三件套（方案 1）
        # 保留主 C / 副 C / 核心在前，其余按费用升序稳定排序
        ordered_heroes_raw = sorted(
            comp_raw.get("heroes") or [],
            key=lambda h: (
                0 if h.get("isCarry") else (1 if h.get("isSubCarry") else (2 if h.get("isCore") else 3)),
                int(h.get("price") or 1),
                -int(h.get("heroStarNum") or 2),
            ),
        )
        hero_builds: List[HeroBuild] = []
        hero_lookup_map: Dict[str, Tuple[str, str, Dict[int, Tuple[float, int]]]] = {}
        c_hero_payloads = hero_equips_raw.get(cid, {})
        for h_raw in ordered_heroes_raw:
            hid = str(h_raw["heroId"])
            hb, eq_map = _build_hero_equipment(
                h_raw, hero_dict, c_hero_payloads.get(hid, {}), equip_type_by_id, effective_cfg
            )
            hero_builds.append(hb)
            hero_lookup_map[hid] = (hb.name, hb.short_name, eq_map)
            if hb.picture:
                icon_urls.add(hb.picture)
            for it in hb.items:
                if it.picture:
                    icon_urls.add(it.picture)

        # 3. 分阶段海克斯严格独立过滤
        hex_stats_by_stage: Dict[str, Dict[str, HexStageStat]] = {st: {} for st in STAGES}
        hex_stats_all: Dict[str, HexStageStat] = {}
        for hx in comp_hexes_raw.get(cid, []):
            hx_id = int(hx.get("hexId") or 0)
            hx_name = (hx.get("name") or "").strip()
            if not hx_name:
                continue
            hx_icon = hx.get("icon") or ""
            # 全阶段兜底统计（仅在阶段无法识别时使用）
            all_sc = int(hx.get("sampleCount") or 0)
            all_pr = float(hx.get("playRate") or 0.0)
            all_avg = float(hx.get("avgPlacement") or 9.0)
            all_t4 = float(hx.get("top4Rate") or 0.0)
            if all_sc >= 3:
                is_low_all = not (
                    all_pr >= effective_cfg.hex_min_play_rate and all_sc >= effective_cfg.hex_min_samples
                )
                stat_all = HexStageStat(
                    hex_id=hx_id,
                    name=hx_name,
                    stage="all",
                    comp_id=cid,
                    comp_name=cname,
                    comp_avg_placement=c_avg,
                    avg_placement=all_avg,
                    sample_count=all_sc,
                    play_rate=all_pr,
                    top4_rate=all_t4,
                    is_low_sample=is_low_all,
                    icon=hx_icon,
                )
                hex_stats_all[hx_name] = stat_all
                if not is_low_all and is_in_top_pool:
                    prev_g = best_hex_all.get(hx_name)
                    if prev_g is None or (stat_all.avg_placement, -stat_all.sample_count) < (
                        prev_g.avg_placement, -prev_g.sample_count
                    ):
                        best_hex_all[hx_name] = stat_all

            # 按单阶段独立过滤（修复网站用三阶段总局数筛选的漏洞）
            for rs in hx.get("roundStats") or []:
                st_label = rs.get("roundLabel")
                if st_label not in STAGES:
                    continue
                raw_hex_stage_rows += 1
                sc = int(rs.get("sampleCount") or 0)
                pr = float(rs.get("playRate") or 0.0)
                avg_p = float(rs.get("avgPlacement") or 9.0)
                t4 = float(rs.get("top4Rate") or 0.0)
                qualified = (
                    pr >= effective_cfg.hex_min_play_rate
                    and sc >= effective_cfg.hex_min_samples
                )
                if qualified:
                    filtered_hex_stage_rows += 1
                elif sc <= 5 and avg_p <= 2.5 and len(dropped_examples) < 12:
                    dropped_examples.append((cname, st_label, hx_name, sc, avg_p))

                if sc >= 3:
                    st_stat = HexStageStat(
                        hex_id=hx_id,
                        name=hx_name,
                        stage=st_label,
                        comp_id=cid,
                        comp_name=cname,
                        comp_avg_placement=c_avg,
                        avg_placement=avg_p,
                        sample_count=sc,
                        play_rate=pr,
                        top4_rate=t4,
                        is_low_sample=not qualified,
                        icon=hx_icon,
                    )
                    hex_stats_by_stage[st_label][hx_name] = st_stat
                    if qualified and is_in_top_pool:
                        prev_s = best_hex_by_stage[st_label].get(hx_name)
                        if prev_s is None or (st_stat.avg_placement, -st_stat.sample_count) < (
                            prev_s.avg_placement, -prev_s.sample_count
                        ):
                            best_hex_by_stage[st_label][hx_name] = st_stat

        # 4. 光明武器与神器推荐 + 最适配棋子
        radiant_recs: List[SpecialEquipRec] = []
        radiant_by_name: Dict[str, SpecialEquipRec] = {}
        artifact_recs: List[SpecialEquipRec] = []
        artifact_by_name: Dict[str, SpecialEquipRec] = {}

        for eq in comp_equips_raw.get(cid, []):
            etype = eq.get("type") or ""
            if etype not in ("光明武器", "神器装备"):
                continue
            eid = int(eq["equipId"])
            ename = (eq.get("name") or "").strip()
            epic = eq.get("picture") or ""
            sc = int(eq.get("sampleCount") or 0)
            pr = float(eq.get("playRate") or 0.0)
            avg_p = float(eq.get("avgPlacement") or 9.0)
            t4 = float(eq.get("top4Rate") or 0.0)
            if sc < 3:
                continue
            qualified = (
                pr >= effective_cfg.special_min_play_rate
                and sc >= effective_cfg.special_min_samples
            )
            bh_id, bh_name, bh_short, bh_avg, bh_sc, bh_low = _pick_best_holder(
                eid, hero_lookup_map, effective_cfg.special_holder_min_samples
            )
            # 若 heroEquips 没命中，检查按需补查的 equip-heroes 结果
            extra_key = f"{cid}:{eid}"
            if not bh_name and extra_key in equip_heroes_extra:
                eh_list = equip_heroes_extra[extra_key]
                qual_eh = [h for h in eh_list if int(h.get("sampleCount") or 0) >= effective_cfg.special_holder_min_samples]
                pool = qual_eh if qual_eh else [h for h in eh_list if int(h.get("sampleCount") or 0) >= 1]
                if pool:
                    if qual_eh:
                        pool.sort(key=lambda h: (float(h.get("avgPlacement") or 9.0), -int(h.get("sampleCount") or 0)))
                        bh_low = False
                    else:
                        pool.sort(key=lambda h: (-int(h.get("sampleCount") or 0), float(h.get("avgPlacement") or 9.0)))
                        bh_low = True
                    best_h = pool[0]
                    bh_id = str(best_h.get("heroId") or "")
                    bh_name = best_h.get("heroName") or hero_dict.get(bh_id, {}).get("name") or ""
                    bh_short = format_short_hero_name(bh_name)
                    bh_avg = float(best_h.get("avgPlacement") or 9.0)
                    bh_sc = int(best_h.get("sampleCount") or 0)

            rec = SpecialEquipRec(
                equip_id=eid,
                name=ename,
                equip_type=etype,
                picture=epic,
                comp_id=cid,
                comp_name=cname,
                avg_placement=avg_p,
                sample_count=sc,
                play_rate=pr,
                top4_rate=t4,
                is_low_sample=not qualified,
                best_hero_id=bh_id,
                best_hero_name=bh_name,
                best_hero_short=bh_short,
                best_hero_avg=bh_avg,
                best_hero_samples=bh_sc,
                best_hero_low_sample=bh_low,
            )
            if epic:
                icon_urls.add(epic)
            if etype == "光明武器":
                radiant_by_name[ename] = rec
                radiant_recs.append(rec)
                if qualified and is_in_top_pool:
                    pg = best_radiant_global.get(ename)
                    if pg is None or (rec.avg_placement, -rec.sample_count) < (pg.avg_placement, -pg.sample_count):
                        best_radiant_global[ename] = rec
            else:
                artifact_by_name[ename] = rec
                artifact_recs.append(rec)
                if qualified and is_in_top_pool:
                    pg = best_artifact_global.get(ename)
                    if pg is None or (rec.avg_placement, -rec.sample_count) < (pg.avg_placement, -pg.sample_count):
                        best_artifact_global[ename] = rec

        # 达标优先排序，然后按平均排名升序
        radiant_recs.sort(key=lambda r: (r.is_low_sample, r.avg_placement, -r.sample_count))
        artifact_recs.sort(key=lambda r: (r.is_low_sample, r.avg_placement, -r.sample_count))

        # 若某个达标光明武器不足 2 件，保留所有 >=3 局（已在列表中并标 is_low_sample）
        detail = CompDetail(
            comp_id=cid,
            name=cname,
            tier=str(comp_raw.get("tier") or "—"),
            rank=rank_idx,
            avg_placement=c_avg,
            pick_rate=float(comp_raw.get("pickRate") or 0.0),
            top4_rate=float(comp_raw.get("top4Rate") or 0.0),
            top_rate=float(comp_raw.get("topRate") or 0.0),
            sample_count=int(comp_raw.get("sampleCount") or 0),
            heroes=hero_builds,
            hex_stats_by_stage=hex_stats_by_stage,
            hex_stats_all=hex_stats_all,
            radiant_recs=radiant_recs,
            radiant_by_name=radiant_by_name,
            artifact_recs=artifact_recs,
            artifact_by_name=artifact_by_name,
        )
        all_comps.append(detail)
        all_comps_by_id[cid] = detail
        if is_in_top_pool:
            comps.append(detail)
            comps_by_id[cid] = detail

    # 为展示用 Top 10 重新编号 1..N（全量列表同样按平均排名升序编号）
    all_comps.sort(key=lambda c: (c.avg_placement, -c.sample_count))
    comps.sort(key=lambda c: (c.avg_placement, -c.sample_count))
    for i, c in enumerate(all_comps, start=1):
        c.rank = i
    for i, c in enumerate(comps, start=1):
        c.rank = i

    return DataBundle(
        set_id=set_id,
        game_version=game_version,
        total_games=total_games,
        fetched_at=raw.get("fetched_at") or datetime.now().strftime("%H:%M:%S"),
        comps=comps,
        comps_by_id=comps_by_id,
        all_comps=all_comps,
        all_comps_by_id=all_comps_by_id,
        all_hex_names=all_hex_names,
        all_artifact_names=sorted(artifact_names_set),
        all_radiant_names=sorted(radiant_names_set),
        equip_type_by_id=equip_type_by_id,
        best_hex_by_stage=best_hex_by_stage,
        best_hex_all=best_hex_all,
        best_artifact_global=best_artifact_global,
        best_radiant_global=best_radiant_global,
        global_hex_by_stage=global_hex_by_stage,
        global_hex_all=global_hex_all,
        raw_hex_stage_rows=raw_hex_stage_rows,
        filtered_hex_stage_rows=filtered_hex_stage_rows,
        dropped_low_sample_hex_examples=dropped_examples,
        fetch_duration_sec=fetch_duration,
        from_cache=from_cache,
        skipped_sync=skipped_sync,
        fetched_date=str(raw.get("fetched_date") or ""),
        relaxed_comp_filter=relaxed,
        icon_urls=icon_urls,
    )


def rebuild_bundle_from_snapshot(cfg: FilterConfig) -> Optional[DataBundle]:
    """当用户在 UI 调整过滤门槛时，直接用当前内存/本地快照瞬间重算。"""
    raw = _load_snapshot()
    if not raw:
        return None
    return _build_bundle_from_raw(raw, cfg, fetch_duration=0.0, from_cache=True)


def fetch_latest_bundle(
    cfg: FilterConfig,
    on_progress: Optional[Callable[[str], None]] = None,
    allow_cache_fallback: bool = True,
) -> DataBundle:
    """每次启动时并发直连 dataj.cc 拉取最新赛季/版本 Top 10 阵容全量数据。"""
    t0 = time.perf_counter()

    def report(msg: str) -> None:
        if on_progress:
            on_progress(msg)

    try:
        report("正在获取最新版本与基础字典...")
        with ThreadPoolExecutor(max_workers=4) as pool:
            f_comp = pool.submit(_get_text, f"{BASE_URL}/comp")
            f_hero = pool.submit(_get_text, f"{BASE_URL}/hero")
            f_hex = pool.submit(_get_text, f"{BASE_URL}/hex")
            f_equip = pool.submit(_get_text, f"{BASE_URL}/equip")
            comp_html = f_comp.result()
            hero_html = f_hero.result()
            hex_html = f_hex.result()
            equip_html = f_equip.result()

        set_id, game_version, total_games = _parse_version_and_set(comp_html)
        effective_cfg = cfg.scaled_for_version_games(total_games)
        hero_dict = _parse_hero_dict(hero_html, equip_html)
        all_hex_names = _parse_hex_names(hex_html)
        global_hexes_raw = _parse_global_hexes(hex_html)

        report(f"正在筛选 {game_version}（{total_games:,}局）全部阵容...")
        rank_json = _get_json(f"{BASE_URL}/api/web/comp/rank?setId={set_id}&gameVersion={game_version}")
        raw_comps = rank_json.get("data") or []
        if not isinstance(raw_comps, list) or not raw_comps:
            raise RuntimeError("阵容排行接口返回为空")

        top_picked, relaxed = _select_top_comps(raw_comps, effective_cfg)
        top_comp_ids = [str(c["compId"]) for c in top_picked]

        # 全量采集（过滤掉 < 10 局的极少测试孤本，保证速度与搜索覆盖率，当前版本约 32~35 套）
        all_raw = [
            c for c in raw_comps
            if c.get("avgPlacement") is not None and int(c.get("sampleCount") or 0) >= 10
        ]
        all_raw.sort(key=lambda x: (float(x["avgPlacement"]), -int(x.get("sampleCount") or 0)))
        if not all_raw:
            all_raw = list(top_picked)
        top_comps_raw = all_raw

        # 1) 先并发拉取全部阵容的 equips、hexes、heroes（修正形态切换英雄的真实统计 heroId）
        report(f"正在并发同步全部 {len(top_comps_raw)} 套阵容数据...")
        comp_equips_raw: Dict[str, List[dict]] = {}
        comp_hexes_raw: Dict[str, List[dict]] = {}
        comp_heroes_stats: Dict[str, List[dict]] = {}

        meta_tasks = []
        with ThreadPoolExecutor(max_workers=15) as pool:
            for c in top_comps_raw:
                cid = str(c["compId"])
                meta_tasks.append((
                    "equips", cid,
                    pool.submit(_get_json, f"{BASE_URL}/api/web/comp/{cid}/equips?setId={set_id}&gameVersion={game_version}"),
                ))
                meta_tasks.append((
                    "hexes", cid,
                    pool.submit(_get_json, f"{BASE_URL}/api/web/comp/{cid}/hexes?setId={set_id}&gameVersion={game_version}"),
                ))
                meta_tasks.append((
                    "heroes", cid,
                    pool.submit(_get_json, f"{BASE_URL}/api/web/comp/{cid}/heroes?setId={set_id}&gameVersion={game_version}"),
                ))
            for kind, cid, fut in meta_tasks:
                try:
                    data = fut.result().get("data") or {}
                except Exception:
                    continue
                if kind == "equips":
                    comp_equips_raw[cid] = data.get("equips") or []
                elif kind == "hexes":
                    comp_hexes_raw[cid] = data.get("hexes") or []
                elif kind == "heroes":
                    comp_heroes_stats[cid] = data.get("heroes") or []

        # 将每个阵容内棋子的 heroId 纠正为 /comp/{id}/heroes 中同名样本量最大的真实统计 heroId
        for c in top_comps_raw:
            cid = str(c["compId"])
            best_by_name: Dict[str, Tuple[int, str]] = {}
            for hs in comp_heroes_stats.get(cid, []):
                hn = _norm_hero_name(hs.get("heroName") or "")
                sc = int(hs.get("sampleCount") or 0)
                hid = str(hs.get("heroId") or "")
                if not hn or not hid:
                    continue
                prev = best_by_name.get(hn)
                if prev is None or sc > prev[0]:
                    best_by_name[hn] = (sc, hid)
            for h in c.get("heroes") or []:
                hn = _norm_hero_name(h.get("heroName") or "")
                orig_hid = str(h["heroId"])
                if hn in best_by_name:
                    stat_hid = best_by_name[hn][1]
                    if stat_hid != orig_hid:
                        # 确保新 heroId 在头像字典里能找到（找不到时继承原 ID 头像）
                        if stat_hid not in hero_dict and orig_hid in hero_dict:
                            hero_dict[stat_hid] = hero_dict[orig_hid]
                        h["heroId"] = stat_hid

        # 2) 再并发拉取纠正后 heroId 的 hero-equips（18 线程连接池加速全量同步）
        report(f"正在并发同步全部 {len(top_comps_raw)} 套阵容棋子出装...")
        hero_equips_raw: Dict[str, Dict[str, dict]] = {str(c["compId"]): {} for c in top_comps_raw}
        hero_tasks = []
        with ThreadPoolExecutor(max_workers=18) as pool:
            for c in top_comps_raw:
                cid = str(c["compId"])
                for h in c.get("heroes") or []:
                    hid = str(h["heroId"])
                    hero_tasks.append((
                        cid, hid,
                        pool.submit(
                            _get_json,
                            f"{BASE_URL}/api/web/comp/{cid}/hero-equips?setId={set_id}&gameVersion={game_version}&heroId={hid}",
                        ),
                    ))
            for cid, hid, fut in hero_tasks:
                try:
                    hero_equips_raw[cid][hid] = fut.result().get("data") or {}
                except Exception:
                    continue

        # 检查是否有光明/神器未在 heroEquips 命中，如有则按需补查 equip-heroes
        extra_queries: List[Tuple[str, int]] = []
        for c in top_comps_raw:
            cid = str(c["compId"])
            held_ids: Set[int] = set()
            for hdata in hero_equips_raw.get(cid, {}).values():
                for row in hdata.get("heroEquips") or []:
                    eids = row.get("equipIds") or []
                    if len(eids) == 1 and int(row.get("sampleCount") or 0) >= 1:
                        held_ids.add(int(eids[0]))
            for eq in comp_equips_raw.get(cid, []):
                if eq.get("type") in ("光明武器", "神器装备") and int(eq.get("sampleCount") or 0) >= 3:
                    eid = int(eq["equipId"])
                    if eid not in held_ids:
                        extra_queries.append((cid, eid))

        equip_heroes_extra: Dict[str, List[dict]] = {}
        if extra_queries:
            with ThreadPoolExecutor(max_workers=8) as pool:
                futs = {
                    pool.submit(
                        _get_json,
                        f"{BASE_URL}/api/web/comp/{cid}/equip-heroes?setId={set_id}&gameVersion={game_version}&equipId={eid}",
                    ): (cid, eid)
                    for cid, eid in extra_queries[:40]
                }
                for fut in as_completed(futs):
                    cid, eid = futs[fut]
                    try:
                        d = fut.result().get("data") or {}
                        equip_heroes_extra[f"{cid}:{eid}"] = d.get("heroes") or []
                    except Exception:
                        pass

        today_str = datetime.now().strftime("%Y-%m-%d")
        raw_snapshot = {
            "set_id": set_id,
            "game_version": game_version,
            "total_games": total_games,
            "fetched_at": datetime.now().strftime("%H:%M:%S"),
            "fetched_date": today_str,
            "hero_dict": hero_dict,
            "all_hex_names": all_hex_names,
            "global_hexes_raw": global_hexes_raw,
            "top_comps_raw": top_comps_raw,
            "top_comp_ids": top_comp_ids,
            "comp_equips_raw": comp_equips_raw,
            "comp_hexes_raw": comp_hexes_raw,
            "hero_equips_raw": hero_equips_raw,
            "equip_heroes_extra": equip_heroes_extra,
            "relaxed_comp_filter": relaxed,
        }
        _save_snapshot(raw_snapshot)
        elapsed = time.perf_counter() - t0
        bundle = _build_bundle_from_raw(raw_snapshot, cfg, fetch_duration=elapsed, from_cache=False, skipped_sync=False)
        report(f"已更新 {game_version}（{elapsed:.1f}s）")
        return bundle

    except Exception as exc:
        if allow_cache_fallback:
            cached = _load_snapshot()
            if cached:
                elapsed = time.perf_counter() - t0
                bundle = _build_bundle_from_raw(cached, cfg, fetch_duration=elapsed, from_cache=True, skipped_sync=False)
                report(f"联网失败，使用缓存 {bundle.game_version}")
                return bundle
        raise exc


def fetch_if_needed(
    cfg: FilterConfig,
    force: bool = False,
    on_progress: Optional[Callable[[str], None]] = None,
    allow_cache_fallback: bool = True,
) -> DataBundle:
    """每日仅更新一次；若检测到线上赛季/版本号变化或 force=True，则触发全量更新。"""
    if force:
        return fetch_latest_bundle(cfg, on_progress=on_progress, allow_cache_fallback=allow_cache_fallback)

    t0 = time.perf_counter()

    def report(msg: str) -> None:
        if on_progress:
            on_progress(msg)

    cached = _load_snapshot()
    today_str = datetime.now().strftime("%Y-%m-%d")

    # 旧快照缺少 global_hexes_raw 或未采集全量阵容（<=10套）时，自动触发一次更新
    if cached and cached.get("global_hexes_raw") and len(cached.get("top_comps_raw") or []) > 10:
        cached_date = str(cached.get("fetched_date") or "")
        cached_ver = str(cached.get("game_version") or "")
        cached_set = str(cached.get("set_id") or "")
        try:
            report("检查版本更新...")
            comp_html = _get_text(f"{BASE_URL}/comp", timeout=8.0, retries=1)
            online_set, online_ver, _ = _parse_version_and_set(comp_html)
            if (
                cached_date == today_str
                and cached_ver == online_ver
                and cached_set == online_set
            ):
                elapsed = time.perf_counter() - t0
                bundle = _build_bundle_from_raw(
                    cached, cfg, fetch_duration=elapsed, from_cache=True, skipped_sync=True
                )
                report(f"{online_ver} 今日已是最新")
                return bundle
        except Exception:
            if allow_cache_fallback and cached_date == today_str:
                elapsed = time.perf_counter() - t0
                bundle = _build_bundle_from_raw(
                    cached, cfg, fetch_duration=elapsed, from_cache=True, skipped_sync=True
                )
                report(f"离线使用今日缓存 {cached_ver}")
                return bundle

    return fetch_latest_bundle(cfg, on_progress=on_progress, allow_cache_fallback=allow_cache_fallback)


def download_icons(urls: Set[str], on_done: Optional[Callable[[int], None]] = None, max_workers: int = 12) -> int:
    """并发下载缺失的英雄头像和装备图标到本地缓存目录。"""
    ICON_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    missing = [u for u in urls if u and not icon_cache_path(u).exists()]
    if not missing:
        return 0

    def _dl(url: str) -> bool:
        dest = icon_cache_path(url)
        if dest.exists():
            return False
        try:
            r = _SESSION.get(url, timeout=10)
            if r.status_code == 200 and r.content:
                dest.write_bytes(r.content)
                return True
        except Exception:
            pass
        return False

    downloaded = 0
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        for ok in pool.map(_dl, missing):
            if ok:
                downloaded += 1
    if on_done and downloaded > 0:
        on_done(downloaded)
    return downloaded

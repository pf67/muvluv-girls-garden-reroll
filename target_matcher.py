from dataclasses import dataclass, field
import re

@dataclass(frozen=True)
class TargetCharacterSpec:
    target_id: str
    display_name: str
    jp_name: str
    official_zh_names: tuple[str, ...]
    positive_patterns: tuple[re.Pattern[str], ...]
    negative_substrings: tuple[str, ...] = ()
    short_exact_patterns: tuple[re.Pattern[str], ...] = ()


TARGET_SPECS: tuple[TargetCharacterSpec, ...] = (
    TargetCharacterSpec(
        target_id="yuria",
        display_name="尤莉亚 (尤莉亚·巴恩斯)",
        jp_name="ユリア・バーンズ",
        official_zh_names=("尤莉亚·巴恩斯", "尤莉亚·伯恩斯", "尤莉亚"),
        positive_patterns=(
            re.compile(r"尤[莉利][亚娅]"),
            re.compile(r"ユリア"),
        ),
    ),
    TargetCharacterSpec(
        target_id="hiiro",
        display_name="榊野绯世 (官中: 榊野希罗)",
        jp_name="榊野ヒイロ",
        official_zh_names=("榊野希罗", "榊野绯色", "榊野绯世"),
        positive_patterns=(
            re.compile(r"榊野\s*[希绯緋][罗羅色世]"),
            re.compile(r"^榊野$"),
            re.compile(r"榊野ヒイロ"),
        ),
    ),
    TargetCharacterSpec(
        target_id="dorothea",
        display_name="多萝西娅 (多萝西娅·柯克兰)",
        jp_name="ドロテア・カークランド",
        official_zh_names=("多萝西娅·柯克兰", "多萝西娅"),
        positive_patterns=(
            re.compile(r"多[萝蘿洛][西缇][娅婭雅]"),
            re.compile(r"柯克兰"),
            re.compile(r"ドロテア"),
        ),
    ),
    TargetCharacterSpec(
        target_id="evie",
        display_name="埃维 (埃维·莱纳哈特)",
        jp_name="エヴィ・レーナルト",
        official_zh_names=("埃维·莱纳哈特", "埃维"),
        positive_patterns=(
            re.compile(r"埃[维維]"),
            re.compile(r"莱纳哈特"),
            re.compile(r"エヴィ"),
        ),
    ),
    TargetCharacterSpec(
        target_id="laila",
        display_name="蕾拉 (蕾拉·詹金斯)",
        jp_name="レイラ・ジェンキンス",
        official_zh_names=("蕾拉·詹金斯", "蕾拉"),
        positive_patterns=(
            re.compile(r"[蕾莱]拉(?:·詹金斯)?"),
            re.compile(r"詹金斯"),
            re.compile(r"レイラ"),
        ),
    ),
    TargetCharacterSpec(
        target_id="fee",
        display_name="菲 (菲·德雷泽)",
        jp_name="フィー・ドレーゼ",
        official_zh_names=("菲·德雷泽", "菲·德蕾泽", "菲"),
        positive_patterns=(
            re.compile(r"菲\s*[·・]\s*德[雷蕾][泽澤]"),
            re.compile(r"德[雷蕾][泽澤]"),
            # Standalone exact card label "菲" or "[SSR] 菲", excluding 崔亦菲 / 菲尔博尔根 / 芭菲 / 泽菲罗斯
            re.compile(r"(?<![亦崔芭泽澤])菲(?![尔爾卡博])"),
            re.compile(r"フィー・ドレーゼ"),
        ),
        negative_substrings=(
            "崔亦菲",
            "亦菲",
            "菲尔博尔根",
            "菲卡吉",
            "芭菲",
            "泽菲罗斯",
            "菲利",
            "索菲",
        ),
    ),
    TargetCharacterSpec(
        target_id="lydia",
        display_name="莉迪亚 (莉迪亚·埃尔德里奇)",
        jp_name="リディア・エルドリッジ",
        official_zh_names=("莉迪亚·埃尔德里奇", "莉迪亚"),
        positive_patterns=(
            re.compile(r"莉迪[亚娅]"),
            re.compile(r"埃尔德里奇"),
            re.compile(r"リディア"),
        ),
    ),
)


def _match_builtin_spec(alias: str) -> TargetCharacterSpec | None:
    low = alias.lower()
    for spec in TARGET_SPECS:
        if low == spec.target_id.lower() or alias in (spec.jp_name, spec.display_name, *spec.official_zh_names):
            return spec
    hits = match_targets_in_text(alias, allow_short_fee=True, specs=TARGET_SPECS)
    if len(hits) == 1:
        tid = next(iter(hits))
        return next(s for s in TARGET_SPECS if s.target_id == tid)
    return None


def build_target_specs(raw_names: list[str] | tuple[str, ...] | None) -> tuple[TargetCharacterSpec, ...]:
    """
    Resolves user-configured target character names (built-in names/IDs/aliases OR arbitrary custom
    character names such as '鸣泷七彩' or '阿妮丝·贝内特|阿妮丝') into TargetCharacterSpec tuples.
    """
    if raw_names is None:
        return TARGET_SPECS
    resolved: list[TargetCharacterSpec] = []
    seen_ids: set[str] = set()
    for idx, entry in enumerate(raw_names, start=1):
        raw = str(entry).strip()
        if not raw:
            continue
        aliases = [a.strip() for a in re.split(r"[|/／]+", raw) if a.strip()]
        if not aliases:
            continue
        matched_builtin = None
        for alias in aliases:
            matched_builtin = _match_builtin_spec(alias)
            if matched_builtin is not None:
                break
        if matched_builtin is not None:
            if matched_builtin.target_id not in seen_ids:
                seen_ids.add(matched_builtin.target_id)
                resolved.append(matched_builtin)
            continue

        pos_patterns: list[re.Pattern[str]] = []
        short_patterns: list[re.Pattern[str]] = []
        seen_pat_src: set[str] = set()
        for alias in aliases:
            if len(alias) >= 2:
                segs = [re.escape(seg) for seg in re.split(r"[·・\s]+", alias) if seg]
                if segs:
                    joined_pat = r"[·・\s]*".join(segs)
                    if joined_pat not in seen_pat_src:
                        seen_pat_src.add(joined_pat)
                        pos_patterns.append(re.compile(joined_pat))
                if "·" in alias or "・" in alias:
                    for part in re.split(r"[·・]+", alias):
                        part_s = part.strip()
                        if len(part_s) >= 2:
                            esc = re.escape(part_s)
                            if esc not in seen_pat_src:
                                seen_pat_src.add(esc)
                                pos_patterns.append(re.compile(esc))
            else:
                esc_s = rf"^{re.escape(alias)}$"
                if esc_s not in seen_pat_src:
                    seen_pat_src.add(esc_s)
                    short_patterns.append(re.compile(esc_s))

        slug = re.sub(r"\W+", "_", aliases[0]).strip("_") or str(idx)
        tid = f"custom_{idx}_{slug}"
        while tid in seen_ids:
            tid = f"{tid}_x"
        seen_ids.add(tid)
        resolved.append(
            TargetCharacterSpec(
                target_id=tid,
                display_name=aliases[0],
                jp_name=aliases[0],
                official_zh_names=tuple(aliases),
                positive_patterns=tuple(pos_patterns),
                negative_substrings=(),
                short_exact_patterns=tuple(short_patterns),
            )
        )
    return tuple(resolved)


def match_targets_in_text(
    text: str,
    allow_short_fee: bool = False,
    specs: tuple[TargetCharacterSpec, ...] = TARGET_SPECS,
) -> set[str]:
    """
    Matches configured target SSR characters in a single OCR line or VLM card entry.
    `allow_short_fee=False` requires `菲·德雷泽` / `德雷泽` (or custom >=2 char names) on noisy full-screen OCR,
    whereas `allow_short_fee=True` also accepts standalone short aliases inside verified SSR card/history slots.
    """
    cleaned = text.strip()
    if not cleaned:
        return set()

    matched: set[str] = set()
    for spec in specs:
        sanitized = cleaned
        for neg in spec.negative_substrings:
            sanitized = sanitized.replace(neg, " ")
        if spec.target_id == "fee" and not allow_short_fee:
            # Only match full name / surname on raw unsegmented UI text to avoid false positives
            patterns = spec.positive_patterns[:2] + spec.positive_patterns[3:]
        else:
            patterns = spec.positive_patterns + (spec.short_exact_patterns if allow_short_fee else ())
        if any(p.search(sanitized) for p in patterns):
            matched.add(spec.target_id)
    return matched


@dataclass
class RoundGachaTracker:
    """Tracks distinct target SSRs confirmed across a single account's gacha pulls."""
    target_specs: tuple[TargetCharacterSpec, ...] = TARGET_SPECS
    ocr_confirmed_targets: set[str] = field(default_factory=set)
    vlm_confirmed_targets: set[str] = field(default_factory=set)
    pull_records: list[dict] = field(default_factory=list)

    def record_pull_evidence(
        self,
        pull_index: int,
        image_path: str,
        ocr_ssr_entries: list[str],
        vlm_ssr_entries: list[str],
        raw_ocr_lines: list[str] | None = None,
    ) -> dict:
        ocr_hits: set[str] = set()
        for entry in ocr_ssr_entries:
            ocr_hits |= match_targets_in_text(entry, allow_short_fee=True, specs=self.target_specs)
        for line in (raw_ocr_lines or []):
            ocr_hits |= match_targets_in_text(line, allow_short_fee=False, specs=self.target_specs)

        vlm_hits: set[str] = set()
        for entry in vlm_ssr_entries:
            vlm_hits |= match_targets_in_text(entry, allow_short_fee=True, specs=self.target_specs)

        self.ocr_confirmed_targets |= ocr_hits
        self.vlm_confirmed_targets |= vlm_hits

        rec = {
            "pull_index": pull_index,
            "image_path": image_path,
            "ocr_ssr_entries": ocr_ssr_entries,
            "vlm_ssr_entries": vlm_ssr_entries,
            "ocr_hits": sorted(ocr_hits),
            "vlm_hits": sorted(vlm_hits),
        }
        self.pull_records.append(rec)
        return rec

    def evaluate_graduation(self, required_distinct: int = 2) -> dict:
        union_targets = self.ocr_confirmed_targets | self.vlm_confirmed_targets
        inter_targets = self.ocr_confirmed_targets & self.vlm_confirmed_targets
        id_to_name = {s.target_id: s.display_name for s in self.target_specs}

        if len(inter_targets) >= required_distinct:
            return {
                "decision": "graduate_confirmed",
                "should_stop": True,
                "distinct_count": len(inter_targets),
                "matched_ids": sorted(inter_targets),
                "matched_names": [id_to_name[i] for i in sorted(inter_targets)],
                "reason": f"OCR 与 VLM 双证据同时确认命中 {len(inter_targets)} 名不同目标 SSR",
            }
        if len(union_targets) >= required_distinct:
            # Fail-closed! Never delete an account if either OCR or VLM saw >= 2 distinct targets!
            return {
                "decision": "hold_for_human_review",
                "should_stop": True,
                "distinct_count": len(union_targets),
                "matched_ids": sorted(union_targets),
                "matched_names": [id_to_name[i] for i in sorted(union_targets)],
                "ocr_only": sorted(self.ocr_confirmed_targets),
                "vlm_only": sorted(self.vlm_confirmed_targets),
                "reason": (
                    f"防误删保护触发：单侧或合并证据检测到 {len(union_targets)} 名不同目标 SSR "
                    f"(OCR={sorted(self.ocr_confirmed_targets)}, VLM={sorted(self.vlm_confirmed_targets)})，已停机保号待人工确认"
                ),
            }
        return {
            "decision": "reset_and_continue",
            "should_stop": False,
            "distinct_count": len(union_targets),
            "matched_ids": sorted(union_targets),
            "matched_names": [id_to_name[i] for i in sorted(union_targets)],
            "reason": f"本轮仅命中 {len(union_targets)} 名不同目标 SSR（不足 {required_distinct} 名），执行重置进入下一轮",
        }

"""
Muv-Luv Girls Garden X (Muv-Luv 少女庭园) Automated Reroll Runner
Architecture:
  Observe (WGC stream / PrintWindow) -> Fast Deterministic Visual FSM / VLM Fallback ->
  Execute (Click / Drag / Ctrl-Skip / Clear+Type) -> Post-Action Frame Verification ->
  Hash-Linked Episode Ledger + Fail-Closed Dual-Evidence SSR Gate.
"""

from reroll_session import *
from reroll_detectors import *
from reroll_round import *

DEFAULT_CONFIG_PATH = ROOT_DIR / "reroll-config.json"


def parse_birthday_value(raw: str) -> tuple[int, int]:
    """Parses birthday strings such as '6-7', '06/07', '6.7', '6月7日' into (month, day)."""
    m_bd = re.fullmatch(r"\s*(\d{1,2})\s*(?:[-/.,月\s])\s*(\d{1,2})\s*日?\s*", str(raw))
    if not m_bd:
        raise ValueError(f"无法解析生日格式: {raw!r}（支持 '6-7'、'06/07'、'6.7'、'6月7日'）")
    month, day = int(m_bd.group(1)), int(m_bd.group(2))
    datetime(2024, month, day)
    return month, day


def parse_target_names_arg(values: list[str] | None) -> list[str] | None:
    """Splits CLI target character arguments on commas/semicolons/顿号 while keeping `|` aliases intact."""
    if values is None:
        return None
    out: list[str] = []
    for item in values:
        for part in re.split(r"[,，;；、]+", str(item)):
            cleaned = part.strip()
            if cleaned:
                out.append(cleaned)
    return out


def resolve_runtime_settings(args: argparse.Namespace) -> dict:
    """Loads reroll-config.json (if present) and applies explicit CLI overrides with strict validation."""
    cfg_arg = getattr(args, "config", None)
    cfg_path = pathlib.Path(cfg_arg) if cfg_arg else DEFAULT_CONFIG_PATH
    cfg: dict = {}
    if cfg_arg and not cfg_path.is_file():
        raise FileNotFoundError(f"找不到指定的配置文件: {cfg_path}")
    if cfg_path.is_file():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))

    game_cfg = cfg.get("game") if isinstance(cfg.get("game"), dict) else {}
    ocr_cfg = cfg.get("ocr") if isinstance(cfg.get("ocr"), dict) else {}
    vlm_cfg = cfg.get("vlm") if isinstance(cfg.get("vlm"), dict) else {}
    bd_cfg = cfg.get("birthday")
    gacha_cfg = cfg.get("gacha") if isinstance(cfg.get("gacha"), dict) else {}
    runner_cfg = cfg.get("runner") if isinstance(cfg.get("runner"), dict) else {}

    game_exe = getattr(args, "game_exe", None)
    if game_exe is None:
        game_exe = game_cfg.get("exePath")
    ocr_url = getattr(args, "ocr_url", None)
    if ocr_url is None:
        ocr_url = ocr_cfg.get("baseUrl")
    vlm_url = getattr(args, "vlm_url", None)
    if vlm_url is None:
        vlm_url = vlm_cfg.get("baseUrl")
    vlm_model = getattr(args, "vlm_model", None)
    if vlm_model is None:
        vlm_model = vlm_cfg.get("model")
    vlm_api_key = getattr(args, "vlm_api_key", None)
    if vlm_api_key is None:
        vlm_api_key = vlm_cfg.get("apiKey")

    if getattr(args, "birthday", None):
        b_month, b_day = parse_birthday_value(args.birthday)
    elif isinstance(bd_cfg, str):
        b_month, b_day = parse_birthday_value(bd_cfg)
    elif isinstance(bd_cfg, dict):
        b_month = int(bd_cfg.get("month", 6))
        b_day = int(bd_cfg.get("day", 7))
    else:
        b_month, b_day = 6, 7

    if getattr(args, "birthday_month", None) is not None:
        b_month = int(args.birthday_month)
    if getattr(args, "birthday_day", None) is not None:
        b_day = int(args.birthday_day)
    try:
        datetime(2024, b_month, b_day)
    except ValueError as e:
        raise ValueError(f"无效生日日期: {b_month}月{b_day}日") from e

    cli_targets = parse_target_names_arg(getattr(args, "target_characters", None))
    if cli_targets is not None:
        raw_targets: list[str] | None = cli_targets
    elif "targetCharacters" in gacha_cfg and gacha_cfg["targetCharacters"] is not None:
        cfg_t = gacha_cfg["targetCharacters"]
        if isinstance(cfg_t, str):
            raw_targets = parse_target_names_arg([cfg_t])
        else:
            raw_targets = [str(x).strip() for x in cfg_t if str(x).strip()]
    else:
        raw_targets = None

    target_specs = build_target_specs(raw_targets)
    if not target_specs:
        raise ValueError("目标角色列表不能为空，请至少配置 1 名目标角色。")

    req_cli = getattr(args, "required_target_count", None)
    required_target_count = int(req_cli if req_cli is not None else gacha_cfg.get("requiredTargetCount", 2))
    if required_target_count < 1 or required_target_count > len(target_specs):
        raise ValueError(
            f"需要抽取的目标角色个数 ({required_target_count}) 必须在 1 ~ {len(target_specs)} 之间（当前目标角色共 {len(target_specs)} 名）。"
        )

    max_rounds_cli = getattr(args, "max_rounds", None)
    max_rounds = int(max_rounds_cli if max_rounds_cli is not None else runner_cfg.get("maxRounds", 50))
    if max_rounds < 1:
        raise ValueError(f"maxRounds 必须 >= 1，当前为 {max_rounds}")

    idle_cli = getattr(args, "idle_guard_ms", None)
    idle_guard_ms = int(idle_cli if idle_cli is not None else runner_cfg.get("idleGuardMs", 1800))
    if idle_guard_ms < 0:
        raise ValueError(f"idleGuardMs 不能为负数，当前为 {idle_guard_ms}")

    return {
        "config_path": str(cfg_path) if cfg_path.is_file() else "",
        "game_exe": str(game_exe).strip() if (game_exe is not None and str(game_exe).strip()) else None,
        "ocr_url": str(ocr_url) if ocr_url is not None else None,
        "vlm_url": str(vlm_url) if vlm_url is not None else None,
        "vlm_model": str(vlm_model) if vlm_model is not None else None,
        "vlm_api_key": str(vlm_api_key) if vlm_api_key is not None else None,
        "birthday_month": b_month,
        "birthday_day": b_day,
        "target_specs": target_specs,
        "target_names": [s.display_name for s in target_specs],
        "required_target_count": required_target_count,
        "max_rounds": max_rounds,
        "idle_guard_ms": idle_guard_ms,
    }


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Muv-Luv Girls Garden X Automated Reroll Runner")
    parser.add_argument("--config", type=str, default=None, help="JSON 配置文件路径 (默认读取同目录 reroll-config.json)")
    parser.add_argument("--game-exe", type=str, default=None, help="游戏主程序 muv_luv_girlsgardenx_cl.exe 路径")
    parser.add_argument("--ocr-url", type=str, default=None, help="OCR 服务地址 (如 http://127.0.0.1:18082)")
    parser.add_argument("--vlm-url", type=str, default=None, help="VLM OpenAI API 地址 (如 http://127.0.0.1:18080/v1)")
    parser.add_argument("--vlm-model", type=str, default=None, help="VLM 模型名 (设为 auto 则自动读取 /v1/models)")
    parser.add_argument("--vlm-api-key", type=str, default=None, help="VLM Bearer API Key (可选)")
    parser.add_argument("--max-rounds", type=int, default=None, help="最大自动刷初始轮数 (默认读取配置或 50)")
    parser.add_argument("--birthday", type=str, default=None, help="固定生日 (如 '6-7'、'06/07'、'6月7日')")
    parser.add_argument("--birthday-month", type=int, default=None, help="固定生日月份")
    parser.add_argument("--birthday-day", type=int, default=None, help="固定生日日期")
    parser.add_argument(
        "--target-characters",
        nargs="+",
        default=None,
        help="目标 SSR 角色名列表 (支持空格或逗号分隔，支持 '名称|别名')",
    )
    parser.add_argument(
        "--required-target-count",
        "--target-count",
        dest="required_target_count",
        type=int,
        default=None,
        help="一轮需命中的不同目标 SSR 最少个数 (默认读取配置或 2)",
    )
    parser.add_argument("--keep-current-first", action="store_true", help="第1轮不清除当前登录状态，直接接着当前进度玩")
    parser.add_argument("--force-reset-first", action="store_true", help="强制清除当前窗口与凭证重新登录（即使当前处于新号生日/序章页）")
    parser.add_argument("--idle-guard-ms", type=int, default=None, help="物理键鼠避让开启(>0则在鼠标移动时礼让)")
    args = parser.parse_args()

    settings = resolve_runtime_settings(args)
    runtime_paths = m.configure_runtime_paths(game_exe=settings["game_exe"])
    endpoints = m.configure_endpoints(
        ocr_url=settings["ocr_url"],
        vlm_url=settings["vlm_url"],
        vlm_model=settings["vlm_model"],
        vlm_api_key=settings["vlm_api_key"],
    )
    check_local_ai_services()
    backup_account_state("pre-autorun")

    run_id = datetime.now().strftime("run-%Y%m%d-%H%M%S")
    log_info(f"=== 启动《Muv-Luv 少女庭园》自动刷初始 ({run_id}) ===")
    if settings["config_path"]:
        log_info(f"配置文件: {settings['config_path']}")
    log_info(f"游戏路径: {runtime_paths['game_exe']} | WGC={runtime_paths['wgc_helper']}")
    log_info(f"服务端点: OCR={endpoints['ocr_url']} | VLM={endpoints['vlm_url']} (model={endpoints['vlm_model']})")
    log_info(f"毕业条件: 目标SSR {settings['target_names']} 命中 >= {settings['required_target_count']} 名不同角色")
    log_info(
        f"固定设定: 普通招募(常驻池) | 生日 {settings['birthday_month']}月{settings['birthday_day']}日 "
        f"| 最大轮数 {settings['max_rounds']} | 键鼠避让 {settings['idle_guard_ms']}ms"
    )

    reusable_fresh = False
    reusable_reason = ""
    existing_pid = m.MuvLuvWindowDriver.find_pid()
    if existing_pid is not None and not args.force_reset_first and not args.keep_current_first:
        try:
            probe_drv = m.MuvLuvWindowDriver.attach_or_launch(launch_if_missing=False, timeout_s=5.0)
            reusable_fresh, reusable_reason = is_reusable_fresh_window(probe_drv)
            probe_drv.close_stream()
        except Exception:
            reusable_fresh = False

    run_root = RUNS_DIR / run_id
    run_root.mkdir(parents=True, exist_ok=True)
    ledger = EpisodeLedger(run_root / "episode-ledger.jsonl")

    if not args.keep_current_first:
        if reusable_fresh:
            log_info(f"[Init] {reusable_reason} —— 直接接管当前新号窗口（免除重复滑块验证）！")
        else:
            log_info("[Init] 检测到已玩过的旧账号记录，立即清除本地残留登录凭证...")
            clear_local_guest_credentials_offline()

    drv = m.MuvLuvWindowDriver.attach_or_launch(launch_if_missing=True, timeout_s=45.0)
    m.mute_process_audio_sessions(drv.pid)
    if not reusable_fresh and existing_pid is None:
        time.sleep(3.5)

    max_rounds = settings["max_rounds"]
    for round_idx in range(1, max_rounds + 1):
        log_info(f"--- 开始第 {round_idx}/{max_rounds} 轮 ---")
        drv, outcome = execute_round(
            drv=drv,
            round_idx=round_idx,
            run_root=run_root,
            ledger=ledger,
            birthday_month=settings["birthday_month"],
            birthday_day=settings["birthday_day"],
            idle_guard_ms=settings["idle_guard_ms"],
            target_specs=settings["target_specs"],
            required_target_count=settings["required_target_count"],
        )
        verdict = outcome["verdict"]
        if verdict["should_stop"]:
            drv.close_stream()
            is_graduated = verdict.get("decision") in ("graduate_confirmed", "graduated_stop")
            backup_tag = f"graduated-round{round_idx:03d}" if is_graduated else f"paused-round{round_idx:03d}"
            win_backup = backup_account_state(backup_tag)
            summary_path = run_root / "FINAL_VERDICT.json"
            summary = {
                "run_id": run_id,
                "stopped_at_round": round_idx,
                "config": {
                    "ocrUrl": endpoints["ocr_url"],
                    "vlmUrl": endpoints["vlm_url"],
                    "vlmModel": endpoints["vlm_model"],
                    "birthday": f"{settings['birthday_month']}月{settings['birthday_day']}日",
                    "targetCharacters": settings["target_names"],
                    "requiredTargetCount": settings["required_target_count"],
                    "maxRounds": settings["max_rounds"],
                    "idleGuardMs": settings["idle_guard_ms"],
                },
                "verdict": verdict,
                "backup_dir": str(win_backup),
                "round_dir": outcome["round_dir"],
            }
            summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            print("\a", end="", flush=True)
            if is_graduated:
                log_info("🎉🎉🎉 [已停机保号] " + verdict["reason"])
            else:
                log_info("⚠️ [安全暂停] " + verdict["reason"])
            log_info(f"命中角色: {verdict.get('matched_names', [])}")
            log_info(f"凭证备份目录: {win_backup}")
            log_info(f"完整战报文件: {summary_path}")
            return

    drv.close_stream()
    log_info(f"已达到最大轮数上限 ({max_rounds})，脚本安全结束。")


if __name__ == "__main__":
    main()

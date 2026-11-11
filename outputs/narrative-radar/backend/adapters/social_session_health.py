"""Local-only credential readiness; never treats configuration as a live login."""
from hashlib import sha256
import json
import os
from pathlib import Path

from backend.adapters.xueqiu_source import load_settings


def xueqiu_session_health(root, config_path=None):
    root = Path(root)
    config_path = Path(config_path) if config_path else root / "config/social.local.json"
    cookie, authors = load_settings(config_path)
    fingerprint = sha256(cookie.encode()).hexdigest()
    stops = []
    unreadable = []
    for relative in (
        ".private-social/etf-onboarding-social-v14/source-stops.json",
        ".private-social/daily-collection/source-stops.json",
    ):
        path = root / relative
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            item = data.get("xueqiu", {})
            if not isinstance(item, dict):
                raise ValueError("Invalid stop record")
        except (OSError, ValueError, AttributeError):
            unreadable.append(relative)
            continue
        # Neither the credential nor its fingerprint needs to leave this function.
        if cookie and item.get("fingerprint") == fingerprint and item.get("requires_user_refresh") is True:
            stops.append({"source": relative, "reason": item.get("status"),
                          "recorded_at": item.get("recorded_at")})
    state = ("missing_login_config" if not cookie else "stop_state_unreadable" if unreadable
             else "requires_normal_login_refresh" if stops else "configured_not_live_verified")
    return {"platform": "xueqiu", "route": "existing_cookie_adapter", "state": state,
            "cookie_configured": bool(cookie), "configured_author_count": len(authors),
            "network_checked": False, "login_verified": False, "config_path": str(config_path),
            "same_configuration_stops": stops, "unreadable_stop_files": unreadable,
            "credential_environment_override": bool(os.environ.get("XUEQIU_COOKIE")),
            "next_action": ("本人正常登录雪球后，更新本机配置；环境变量优先，旧停止记录保留。"
                            if state != "configured_not_live_verified" else
                            "尚未实测登录；下一次显式有界采集才能验证。")}

"""Explicit owner-browser intake. Outputs compact metadata, never credentials/text."""
import argparse
import json
from pathlib import Path

from backend.adapters.social_browser_collector import collect, metadata_view, review_session, runtime_status, wait_login


ROOT = Path(__file__).resolve().parent


def main(argv=None):
    parser = argparse.ArgumentParser(description="本人正常登录后的有界可见网页采集；不读取 Cookie，不调用社交 API。")
    parser.add_argument("command", choices=("status", "wait-login", "review-session", "collect"))
    parser.add_argument("--platform", required=True, choices=("xueqiu", "weibo", "xiaohongshu"))
    parser.add_argument("--state-root", "--root", dest="root", type=Path, default=ROOT)
    parser.add_argument("--channel", choices=("msedge", "chrome", "chromium"), default="msedge")
    parser.add_argument("--query", action="append", default=[])
    parser.add_argument("--max-details", type=int, default=5)
    parser.add_argument("--timeout-seconds", type=int, default=300)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--navigation-mode", choices=("direct", "visible_ui"), default=None,
                        help="小红书可使用已登录的可见搜索框；不自动清除旧停止记录。")
    parser.add_argument("--human-confirmed-search", action="store_true",
                        help="仅在可信用户刚确认同词结果可见后，授权一次普通搜索可用性复核；不是自动重试。")
    args = parser.parse_args(argv)
    navigation_mode = args.navigation_mode or ("visible_ui" if args.platform == "xiaohongshu" else "direct")
    try:
        if args.human_confirmed_search and args.command != "review-session":
            raise ValueError("Human-confirmed search applies only to explicit session review")
        if args.command == "status":
            result = runtime_status(args.root, args.platform, args.channel)
        elif args.command == "wait-login":
            result = wait_login(args.root, args.platform, channel=args.channel, timeout_seconds=args.timeout_seconds)
        elif args.command == "review-session":
            if len(args.query) != 1:
                raise ValueError("One exact stopped query required for manual session review")
            result = review_session(args.root, args.platform, args.query[0], channel=args.channel, timeout_seconds=args.timeout_seconds,
                                    human_confirmed_search=args.human_confirmed_search, navigation_mode=navigation_mode)
        else:
            result = metadata_view(collect(args.root, args.platform, args.query, max_details=args.max_details,
                                           channel=args.channel, output=args.output, navigation_mode=navigation_mode))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, TypeError, KeyError, OSError, RuntimeError) as exc:
        print(json.dumps({"status": "invalid_local_configuration_or_private_output", "error_type": type(exc).__name__,
                          "credentials_withheld": True, "source_text_withheld": True}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

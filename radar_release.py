"""Read the same versioned manifest from the official GitHub release page."""
import base64
import hashlib
import re
from datetime import datetime, timedelta, timezone

import httpx
from bs4 import BeautifulSoup
from jobradar import local


def release_digests():
    base = f"/{local.REPO}/releases/download/{local.RELEASE_TAG}/"
    page = f"https://github.com/{local.REPO}/releases/expanded_assets/{local.RELEASE_TAG}"
    with httpx.Client(timeout=25, follow_redirects=True) as client:
        response = client.get(page)
        response.raise_for_status()
        assets = {}
        for item in BeautifulSoup(response.text, "html.parser").select("li"):
            link = item.select_one("a[href]")
            stamp = item.select_one("[datetime]")
            digest = re.search(r"\bsha256:([a-f0-9]{64})\b", item.get_text(" ", strip=True))
            if link and stamp and digest and link["href"].startswith(base):
                assets[link["href"][len(base):]] = stamp["datetime"], digest[1]
        manifests = [(date, name) for name, (date, _) in assets.items()
                     if re.fullmatch(r"manifest-[a-f0-9]{20}-[a-f0-9]{20}\.json", name)]
        if not manifests:
            raise ValueError("发布页没有带完整校验值的快照清单")
        stamp, name = max(manifests)
        if datetime.fromisoformat(stamp) < datetime.now(timezone.utc) - timedelta(hours=48):
            raise ValueError("发布页清单超过 48 小时，保留本地快照")
        response = client.get(local.github_url(name))
        response.raise_for_status()
    digest = hashlib.sha256(response.content).hexdigest()
    if digest != assets[name][1] or not name.endswith("-" + digest[:20] + ".json"):
        raise ValueError("快照清单摘要不匹配")
    body = base64.b64encode(response.content).decode("ascii")
    verified = local.snapshot_digests({"body": f"<!--jobradar-snapshot:{body}-->"})
    if not name.startswith(f"manifest-{verified.generation}-"):
        raise ValueError("清单版本与发布文件名不一致")
    for key, asset in verified.asset_names.items():
        if asset not in assets or verified[key] != "sha256:" + assets[asset][1]:
            raise ValueError("数据包与发布页摘要不一致")
    return verified


if __name__ == "__main__":
    # This helper runs in its own process. Keep upstream file locking, digest checks,
    # database validation and atomic activation with the previous snapshot retained.
    from jobradar import cli
    try:
        verified = release_digests()
    except (ValueError, httpx.HTTPError) as exc:
        raise SystemExit(f"官方发布页核验失败（{type(exc).__name__}）") from None
    local.remote_digests = lambda: verified
    cli.main(["update", "--plain-text", "--no-index", "--keep", "2"])

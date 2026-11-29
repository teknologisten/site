from markupsafe import Markup


def script(ads_cfg: dict) -> str:
    if not ads_cfg.get("enabled"):
        return ""
    client = ads_cfg.get("client_id", "")
    if not client:
        return ""
    return (
        f'<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js'
        f'?client={client}" crossorigin="anonymous"></script>'
    )


def slot(name: str, ads_cfg: dict) -> Markup:
    """Render a Google AdSense slot, or a visible placeholder while unconfigured."""
    client = ads_cfg.get("client_id", "")
    slot_id = ads_cfg.get("slots", {}).get(name, "")
    if ads_cfg.get("enabled") and client and slot_id:
        return Markup(
            f'<div class="ad-slot ad-slot--{name}">'
            f'<ins class="adsbygoogle" style="display:block" '
            f'data-ad-client="{client}" data-ad-slot="{slot_id}" '
            f'data-ad-format="auto" data-full-width-responsive="true"></ins>'
            f'<script>(adsbygoogle = window.adsbygoogle || []).push({{}});</script>'
            f"</div>"
        )
    return Markup(f'<div class="ad-slot ad-slot--{name} ad-slot--placeholder">Annonseplass: {name}</div>')


def configure(cfg: dict) -> dict:
    ads = dict(cfg.get("ads", {}))
    ads["client_id"] = ads.get("client_id") or _env_client()
    return ads


def _env_client() -> str:
    import os

    return os.environ.get("ADS_CLIENT_ID", "")

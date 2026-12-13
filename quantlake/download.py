"""Downloader: fetches Binance public-data zips, verifies the published SHA-256, saves a .sha256 sidecar.
Idempotent: a file whose checksum already verifies is skipped."""

import datetime as dt
import hashlib
import json

import requests

from .config import Cfg

BASE = "https://data.binance.vision/data"


def urls(sym, month):
    return {
        "aggTrades": f"{BASE}/spot/monthly/aggTrades/{sym}/{sym}-aggTrades-{month}.zip",
        "klines": f"{BASE}/spot/monthly/klines/{sym}/1m/{sym}-1m-{month}.zip",
        "fundingRate": f"{BASE}/futures/um/monthly/fundingRate/{sym}/{sym}-fundingRate-{month}.zip",
    }


def sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(chunk):
            h.update(b)
    return h.hexdigest()


def fetch(url, dest):
    side = dest.with_suffix(dest.suffix + ".sha256")
    print(f"  checking {dest.name}", flush=True)
    chk = requests.get(url + ".CHECKSUM", timeout=60)
    if chk.status_code != 200:
        # Allow an already verified local archive to be reused when offline.
        if dest.exists() and side.exists():
            saved = side.read_text().strip().split()
            if saved and sha256(dest) == saved[0].lower():
                return True
        print(f"  ! not available: {url}")
        return False
    parts = chk.text.strip().split()
    if not parts:
        raise RuntimeError(f"empty checksum response for {url}")
    expected = parts[0].lower()
    if dest.exists() and sha256(dest) == expected:
        side.write_text(expected)
        print(f"  verified existing {dest.name}", flush=True)
        return True
    partial = dest.with_name(dest.name + ".part")
    try:
        with requests.get(url, stream=True, timeout=120) as r:
            r.raise_for_status()
            total = int(r.headers.get("Content-Length") or 0)
            if total:
                print(f"  downloading {dest.name} ({total / (1024**3):.2f} GiB)", flush=True)
            else:
                print(f"  downloading {dest.name} (size unknown)", flush=True)
            with open(partial, "wb") as f:
                received = 0
                last_reported = 0
                for chunk in r.iter_content(1 << 20):
                    if chunk:
                        f.write(chunk)
                        received += len(chunk)
                        if received - last_reported >= 128 * 1024 * 1024:
                            if total:
                                print(
                                    f"    {received / (1024**3):.2f} / {total / (1024**3):.2f} GiB "
                                    f"({100 * received / total:.1f}%)",
                                    flush=True,
                                )
                            else:
                                print(f"    {received / (1024**3):.2f} GiB received", flush=True)
                            last_reported = received
                if received and received != last_reported:
                    print(f"    {received / (1024**3):.2f} GiB received", flush=True)
        if sha256(partial) != expected:
            raise RuntimeError(f"checksum mismatch for {url}")
        partial.replace(dest)
    finally:
        if partial.exists():
            partial.unlink()
    side.write_text(expected)
    print(f"  ok {dest.name}")
    return True


def exchange_info(cfg: Cfg):
    """Dated snapshot of instrument specs; run it regularly (e.g. weekly) to give SCD2 real history."""
    syms = json.dumps(cfg.symbols, separators=(",", ":"))
    for host in ("https://api.binance.com", "https://api.binance.vision"):
        try:
            r = requests.get(f"{host}/api/v3/exchangeInfo", params={"symbols": syms}, timeout=30)
            r.raise_for_status()
            d = cfg.raw / "exchange_info"
            d.mkdir(exist_ok=True)
            (d / f"{dt.date.today().isoformat()}.json").write_text(r.text)
            return True
        except Exception as e:  # noqa
            print("  exchangeInfo failed on", host, e)
    return False


def run(cfg: Cfg):
    for kind in ("aggTrades", "klines", "fundingRate"):
        (cfg.raw / kind).mkdir(parents=True, exist_ok=True)
    unavailable = []
    for s in cfg.symbols:
        for m in cfg.months:
            for kind, u in urls(s, m).items():
                if not fetch(u, cfg.raw / kind / u.rsplit("/", 1)[1]):
                    unavailable.append(u)
    if unavailable:
        sample = "\n  ".join(unavailable[:8])
        suffix = "\n  ..." if len(unavailable) > 8 else ""
        raise RuntimeError(
            f"Download incomplete; refusing a partial real-data load. Missing files:\n  {sample}{suffix}"
        )
    if not exchange_info(cfg) and not list((cfg.raw / "exchange_info").glob("*.json")):
        raise RuntimeError(
            "Could not obtain exchangeInfo and no dated snapshot exists under data/raw/exchange_info."
        )

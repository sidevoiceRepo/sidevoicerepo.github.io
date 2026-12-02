#!/usr/bin/env python3
"""发布前自检：这个源能不能被客户端正常用。

跑一遍就知道，不用等手机上加了源才发现是空的。

    python3 tools/check.py _site                       # 只查本地产物
    python3 tools/check.py _site --url https://xxx     # 连线上也一起查
"""
from __future__ import annotations

import argparse
import bz2
import gzip
import hashlib
import json
import lzma
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

OK, FAIL, WARN = "ok", "FAIL", "warn"
results: list[tuple[str, str, str]] = []


def add(level: str, msg: str, detail: str = "") -> None:
    results.append((level, msg, detail))


def sha(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_stanzas(text: str) -> list[dict[str, str]]:
    out = []
    for stanza in text.strip().split("\n\n"):
        if not stanza.strip():
            continue
        d: dict[str, str] = {}
        last = None
        for line in stanza.splitlines():
            if line.startswith((" ", "\t")) and last:
                d[last] += "\n" + line
            elif ":" in line:
                k, v = line.split(":", 1)
                last = k.strip()
                d[last] = v.strip()
        out.append(d)
    return out


def parse_release(text: str) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """Release = 头部字段 + 四段校验和表。"""
    head: dict[str, str] = {}
    tables: dict[str, dict[str, str]] = {}
    current = None
    for line in text.splitlines():
        if line.startswith(" ") and current:
            parts = line.split()
            if len(parts) == 3:
                tables[current][parts[2]] = (parts[0], parts[1])
        elif ":" in line:
            k, v = line.split(":", 1)
            k, v = k.strip(), v.strip()
            if k in ("MD5Sum", "SHA1", "SHA256", "SHA512"):
                current = k
                tables[k] = {}
            else:
                head[k] = v
                current = None
    return head, tables


def check(site: Path) -> None:
    # ---- 1. 必备文件
    required = ["Packages", "Release"]
    optional = ["Packages.gz", "Packages.bz2", "Packages.xz",
                "CydiaIcon.png", "sileo-featured.json"]
    for name in required:
        f = site / name
        if f.is_file():
            add(OK, f"{name} 存在", f"{f.stat().st_size:,} B")
        else:
            add(FAIL, f"{name} 缺失", "客户端会直接拒绝这个源")
    for name in optional:
        f = site / name
        add(OK if f.is_file() else WARN, f"{name} {'存在' if f.is_file() else '缺失'}",
            "" if f.is_file() else "可选，但建议补上")

    pkgs = site / "Packages"
    if not pkgs.is_file():
        return

    # ---- 2. Packages
    text = pkgs.read_text("utf-8")
    entries = parse_stanzas(text)
    if not entries:
        # 空索引不算错误：刚建好的源、或临时把某个包下架时都会是空的。
        # 这里必须放行，否则 CI 失败会导致 Pages 不重新部署，
        # 已经下架的包会继续挂在线上下载到。
        add(WARN, "Packages 是空的",
            "debs/ 里没有 .deb —— 源能加，但看不到任何插件")
    else:
        add(OK, f"Packages 有 {len(entries)} 个包", "")

    for e in entries:
        pkg = e.get("Package", "?")
        for field in ("Package", "Version", "Architecture", "Description",
                      "Maintainer", "Filename", "Size", "SHA256"):
            if not e.get(field):
                add(FAIL, f"{pkg}: 缺 {field}", "")
        fn = e.get("Filename", "")
        if fn.startswith(("/", "http")):
            add(FAIL, f"{pkg}: Filename 必须是相对路径", fn)
        elif fn:
            f = site / fn
            if not f.is_file():
                add(FAIL, f"{pkg}: Filename 指向的文件不存在", fn)
            else:
                if e.get("Size") and int(e["Size"]) != f.stat().st_size:
                    add(FAIL, f"{pkg}: Size 对不上", f'索引 {e["Size"]} / 实际 {f.stat().st_size}')
                if e.get("SHA256") and e["SHA256"].lower() != sha(f, "sha256"):
                    add(FAIL, f"{pkg}: SHA256 对不上", "")
                else:
                    add(OK, f"{pkg}: 文件与校验和一致", f"{f.name}")
        # Sileo 字段
        if e.get("SileoDepiction"):
            url = e["SileoDepiction"]
            rel = url.split("/depictions/", 1)[-1] if "/depictions/" in url else ""
            if rel and not (site / "depictions" / rel).is_file():
                add(FAIL, f"{pkg}: SileoDepiction 指向的文件不存在", url)
            else:
                add(OK, f"{pkg}: SileoDepiction 可用", "")
        if e.get("Depiction") and not e.get("SileoDepiction"):
            add(WARN, f"{pkg}: 只有 Depiction 没有 SileoDepiction", "Sileo 会退化成网页")

    # ---- 3. 压缩索引与未压缩一致
    for name, opener in (("Packages.gz", lambda p: gzip.decompress(p.read_bytes())),
                         ("Packages.bz2", lambda p: bz2.decompress(p.read_bytes())),
                         ("Packages.xz", lambda p: lzma.decompress(p.read_bytes()))):
        f = site / name
        if not f.is_file():
            continue
        try:
            if opener(f).decode("utf-8") == text:
                add(OK, f"{name} 解压后与 Packages 一致", "")
            else:
                add(FAIL, f"{name} 与 Packages 内容不一致", "客户端会看到两个不同的索引")
        except Exception as ex:  # noqa: BLE001
            add(FAIL, f"{name} 解压失败", str(ex))

    # ---- 4. Release
    rel = site / "Release"
    if not rel.is_file():
        return
    head, tables = parse_release(rel.read_text("utf-8"))
    for field in ("Origin", "Label", "Suite", "Version", "Codename",
                  "Architectures", "Components", "Description"):
        if not head.get(field):
            add(FAIL, f"Release 缺 {field}", "")
        else:
            add(OK, f"Release: {field}", head[field][:60])

    if not tables:
        add(FAIL, "Release 没有校验和段", "客户端无法验证索引完整性")
    # Release 里的段名是 MD5Sum/SHA1/SHA256/SHA512，hashlib 要的是 md5/sha1/...
    ALGO = {"MD5Sum": "md5", "SHA1": "sha1", "SHA256": "sha256", "SHA512": "sha512"}
    for algo, table in tables.items():
        hname = ALGO.get(algo, algo.lower())
        if "Release" in table:
            add(FAIL, f"Release 的 {algo} 段包含它自己", "自引用，客户端校验必然失败")
        for name, (digest, size) in table.items():
            f = site / name
            if not f.is_file():
                add(FAIL, f"Release 的 {algo} 段引用了不存在的文件", name)
                continue
            if int(size) != f.stat().st_size:
                add(FAIL, f"Release 的 {algo} 段 size 对不上", name)
            elif digest.lower() != sha(f, hname):
                add(FAIL, f"Release 的 {algo} 段哈希对不上", name)
        add(OK, f"Release 的 {algo} 段校验通过", f"{len(table)} 个文件")

    # ---- 5. 签名
    has_detached = (site / "Release.gpg").is_file()
    has_inline = (site / "InRelease").is_file()
    if has_inline or has_detached:
        keyring = site / "repo.gpg"
        if keyring.is_file():
            args = ["gpg", "--no-default-keyring", "--keyring", str(keyring), "--verify"]
            target = site / "InRelease" if has_inline else site / "Release.gpg"
            r = subprocess.run(args + ([str(target)] if has_inline
                                       else [str(target), str(rel)]),
                               capture_output=True, text=True)
            if r.returncode == 0:
                add(OK, "签名验证通过", "InRelease" if has_inline else "Release.gpg")
            else:
                add(FAIL, "签名验证失败", r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "")
        else:
            add(WARN, "有签名但没有 repo.gpg 公钥", "用户和 apt 拿不到公钥")
    else:
        add(WARN, "源未签名", "客户端会提示「未验证的源」，不致命但不好看")

    # ---- 6. sileo-featured.json
    feat = site / "sileo-featured.json"
    if feat.is_file():
        try:
            d = json.loads(feat.read_text("utf-8"))
            if d.get("class") != "FeaturedBannersView":
                add(FAIL, "sileo-featured.json 的 class 必须是 FeaturedBannersView", d.get("class", ""))
            banners = d.get("banners", [])
            if not banners:
                add(WARN, "精选横幅是空数组", "")
            pkgnames = {e.get("Package") for e in entries}
            for b in banners:
                pkg = b.get("package", "")
                if pkg and pkg not in pkgnames:
                    add(FAIL, f"精选横幅指向不存在的包", pkg)
                else:
                    add(OK, f"精选横幅：{b.get('title', '?')}", pkg)
        except json.JSONDecodeError as ex:
            add(FAIL, "sileo-featured.json 不是合法 JSON", str(ex))

    # ---- 7. depiction 里的图片地址
    for f in sorted((site / "depictions").glob("*.json")) if (site / "depictions").is_dir() else []:
        try:
            d = json.loads(f.read_text("utf-8"))
        except json.JSONDecodeError as ex:
            add(FAIL, f"depiction {f.name} 不是合法 JSON", str(ex))
            continue
        if d.get("class") != "DepictionTabView":
            add(FAIL, f"depiction {f.name} 根 class 必须是 DepictionTabView", d.get("class", ""))
        if d.get("minVersion", "0") < "0.4":
            add(WARN, f"depiction {f.name} 的 minVersion 偏低", d.get("minVersion", ""))
        # 声明类内容必须真的出现在插件详情页，不能只写在仓库首页
        legal = [t for t in d.get("tabs", []) if t.get("tabname") == "使用红线"]
        if not legal:
            add(WARN, f"depiction {f.name} 没有「使用红线」标签页",
                "使用者装了插件后只看得到这里")
        else:
            add(OK, f"depiction {f.name} 已带使用红线声明",
                f"{len(legal[0].get('views', []))} 个视图")
        act = [t for t in d.get("tabs", []) if t.get("tabname") == "如何激活"]
        if not act:
            add(WARN, f"depiction {f.name} 没有「如何激活」标签页",
                "用户装了插件不知道卡密怎么用")
        else:
            add(OK, f"depiction {f.name} 已带激活说明",
                f"{len(act[0].get('views', []))} 个视图")
        urls = []
        _collect_urls(d, urls)
        bad = [u for u in urls
               if "/depictions/" not in u
               and not (site / u.split("sidevoicerepo.github.io/")[-1].lstrip("/")).is_file()]
        if bad:
            add(FAIL, f"depiction {f.name} 引用了不存在的图片", ", ".join(bad[:3]))
        else:
            add(OK, f"depiction {f.name} 合规", f"{len(urls)} 个资源")


def _collect_urls(node, acc: list) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("headerImage", "url", "URL") and isinstance(v, str) and v.startswith("http"):
                acc.append(v)
            else:
                _collect_urls(v, acc)
    elif isinstance(node, list):
        for v in node:
            _collect_urls(v, acc)


def check_remote(base: str) -> None:
    base = base.rstrip("/")
    print(f"\n=== 线上检查 {base} ===")
    for name in ("Packages", "Release", "CydiaIcon.png", "sileo-featured.json"):
        url = f"{base}/{name}"
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=20) as r:
                ctype = r.headers.get("Content-Type", "")
                size = r.headers.get("Content-Length", "?")
                add(OK, f"线上 {name} 可访问", f"{r.status} {ctype} {size}B")
        except Exception as ex:  # noqa: BLE001
            level = WARN if name in ("sileo-featured.json", "CydiaIcon.png") else FAIL
            add(level, f"线上 {name} 不可访问", str(ex))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("site", nargs="?", default="_site")
    ap.add_argument("--url", default="", help="顺便检查线上地址")
    args = ap.parse_args()

    site = Path(args.site)
    if not site.is_dir():
        sys.exit(f"{site} 不存在，先跑 tools/build_repo.py")

    check(site)
    if args.url:
        check_remote(args.url)

    print(f"=== 检查 {site}/ ===")
    for level, msg, detail in results:
        mark = {"ok": "  ok  ", "warn": " warn ", "FAIL": " FAIL "}[level]
        line = f"{mark} {msg}"
        if detail:
            line += f"  —— {detail}"
        print(line)

    fails = sum(1 for r in results if r[0] == FAIL)
    warns = sum(1 for r in results if r[0] == WARN)
    print()
    if fails:
        print(f"结果：{fails} 项失败，{warns} 项警告 —— 修完再发布")
        return 1
    print(f"结果：全部通过（{warns} 项警告）" if warns else "结果：全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
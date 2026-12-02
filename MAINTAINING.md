# 维护手册

这份文档写给**维护者**，不对外展示，也不参与站点构建（`copy_static()` 只复制白名单文件，`_site/` 里没有它）。

普通用户看的说明在 [README.md](README.md)。

---

## 目录结构

```
.
├── config.json          # 源元信息与精选横幅配置
├── index.html           # 落地页模板，插件列表由构建脚本注入
├── CydiaIcon.png        # 源图标，512×512
├── depictions/          # 包的介绍页（SileoDepiction）
├── featured/            # 精选横幅，1920×1080
├── debs/                # 待发布的 .deb 放这里
├── tools/
│   ├── build_repo.py    # 构建索引与签名
│   └── check.py         # 发布前自检
└── .github/workflows/
    └── deploy.yml       # push 到 main 自动构建并发布
```

构建产物在 `_site/`，由 GitHub Pages 托管，不需要提交到仓库。

---

## 发布一个新版本

```bash
# 1. 把 deb 放进 debs/
cp SideVoice_1.0.0_iphoneos-arm64.deb debs/

# 2. 构建
python3 tools/build_repo.py --clean --base-url https://sidevoicerepo.github.io

# 3. 自检
python3 tools/check.py _site

# 4. 推送，GitHub Actions 会自动部署
git add -A && git commit -m "SideVoice 1.0.0" && git push
```

`--base-url` 必须是正式域名。索引里存的是绝对地址，写错会导致手机上图标空白、介绍页打不开。

推送后到 Actions 页面确认 run 是 success，再在 Sileo 里下拉刷新。

---

## 更新插件

包靠 `Package:` 字段识别，不靠文件名；版本靠 `Version:` 判断。

更新就是**改版本号、重新打包、删掉旧包**：

```bash
# control 里 Version: 1.0.0 → 1.1.0
dpkg-deb --root-owner-group -Zxz --build SideVoice \
  debs/com.sidevoice.tweak_1.1.0_iphoneos-arm64.deb

rm debs/com.sidevoice.tweak_1.0.0_iphoneos-arm64.deb   # 删旧包

python3 tools/build_repo.py --clean --base-url https://sidevoicerepo.github.io
python3 tools/check.py _site
git add -A && git commit -m "SideVoice 1.1.0" && git push
```

Sileo 刷新后会出现「更新」按钮。升级会覆盖旧文件，`/var/mobile` 里的用户数据不会被清掉。

几个容易踩的点：

- **只换文件名、不改 `Version`**，客户端会认为没有变化，不会提示更新。
- **包名 `com.sidevoice.tweak` 不能改**，改了等于发了个新插件，老用户不会升级，只会多一个并存包。
- **两个版本的 deb 同时留在 `debs/`** 不会报错，但索引里会出现两条同样的包，旧包白占体积，客户端也只显示一个。
- **下架插件**直接删 deb 重新构建。`check.py` 对空索引只报警告不判失败，所以 CI 不会卡住、下架能生效。

---

## 声明文案只改一处

使用红线（严禁行为）和激活说明**只写在 `config.json` 里**，构建时自动分发到三个地方：

| 位置 | 由谁注入 |
|---|---|
| 仓库落地页 `index.html` | `render_index()` → `_render_legal()` / `_render_activation()` |
| 插件详情页 `depictions/*.json` | `inject_depiction_legal()` / `inject_depiction_activation()` |
| `README.md` | **手写**，改 config 时需要同步 |

`config.json` 里对应的两个键：

```json
"disclaimer": {
  "title": "使用红线（严禁行为）",
  "items": ["...", "..."],
  "note": "如违反上述要求……"
},
"activation": {
  "steps": ["...", "..."],
  "note": "激活码一码一机……",
  "purchase_url": "",
  "purchase_text": "获取激活码"
}
```

几点注意：

- `items` 是数组，**加一条就多一条**，不需要数编号（页面自动生成 `<ol>`）。
- 注入是幂等的：重复构建不会往 depiction 里叠重复的标签页，因为脚本按 `tabname` 和内部的 `_legal_banner` / `_activation_hint` 标记键先去重（标记键写进文件前会被剥掉，不会出现在产物里）。
- `purchase_url` 留空就不渲染购买按钮。填了会同时出现在**落地页**和 **depiction 的「如何激活」页**（`DepictionTableButtonView`）。
- `tools/check.py` 会校验 depiction 里是否真的有「使用红线」和「如何激活」两个标签页，漏了会 warn。

---

## 签名

源已用 GPG 签名，私钥存在仓库的 `GPG_PRIVATE_KEY` secret 里，构建时自动导入，客户端不会提示「未验证的源」。

当前密钥指纹：`09CD3D1287E9A13F8DE720B3BC4E13FD55490B07`

用的是同一把长期密钥。**换密钥等于换了源的身份证**，已加源的用户会校验失败，需要删掉源重加。私钥丢失或泄露时只能换，届时在 README 里通知用户重加。

客户端验证公钥是 `repo.gpg` / `repo.asc`，每次构建都会重新导出。

---

## 排错

**加了源，什么都没有？**
`debs/` 是空的。放个 deb 进去推送即可。

**图标空白 / 介绍页打不开？**
`--base-url` 跟实际部署地址不一致，改完重新构建。

**改了 depiction，手机上没变化？**
Sileo 有缓存，删掉源重加或等几分钟。

**整个源 404（索引文件全打不开，但 index.html 正常）？**
GitHub Pages 的构建模式被重置成 legacy 了，发布的是仓库根目录而不是 `_site/`。检查：

```bash
curl -s -H "Authorization: token $TOKEN" \
  https://api.github.com/repos/sidevoiceRepo/sidevoicerepo.github.io/pages \
  | grep build_type
```

如果是 `legacy`，切回来：

```bash
curl -s -X PUT -H "Authorization: token $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"build_type":"workflow"}' \
  https://api.github.com/repos/sidevoiceRepo/sidevoicerepo.github.io/pages
```

会返回 204，然后再触发一次 workflow：

```bash
curl -s -X POST -H "Authorization: token $TOKEN" \
  -H "Content-Type: application/json" -d '{"ref":"main"}' \
  https://api.github.com/repos/sidevoiceRepo/sidevoicerepo.github.io/actions/workflows/deploy.yml/dispatches
```

删库重建后必然出现这个问题，务必检查。

---

## 参考

- [Sileo 开发者文档](https://developer.getsileo.app/) —— 仓库规范、SileoDepiction 全部字段
- [Debian Repository Format](https://wiki.debian.org/DebianRepository/Format) —— `Release` / `Packages` 权威定义
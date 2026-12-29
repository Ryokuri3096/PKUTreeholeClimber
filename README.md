# 北大树洞洞号爬取脚本

抓取北大树洞（<https://treehole.pku.edu.cn/web/>）指定洞号的正文、元信息与全部评论，
输出可读的 Markdown、原始 JSON 和竖版结果长图 PNG，含图树洞默认下载图片并嵌入长图。

> 仅用于个人学习与对自己账号可正常查看内容的本地备份。请遵守树洞服务协议，
> 保持低频访问（脚本默认每次请求间隔 1 秒），不要大规模爬取或传播他人内容。

## 特点

- 零依赖（长图除外）：抓取与 Markdown/JSON 输出只用 Python 标准库，Python 3.8+ 直接运行；
  长图功能使用 Pillow（本机已安装则开箱即用，缺失时自动跳过并提示）
- 支持单个 / 多个洞号，支持 `123`、`#123`、洞链接等写法
- 自动翻页抓取全部评论（含引用的回复内容、洞主标记）
- 输出 `<洞号>.md`（易读）与 `<洞号>.json`（原始字段，便于二次处理）
- **默认生成结果长图 `<洞号>.png`**：竖版卡片式排版，含正文、标签、洞主徽章、引用回复、彩色 emoji
- 长图中每条评论的回复内容按回复者用**专属颜色的圆角方框**框出：同一回复者颜色前后一致，不同回复者颜色不同
- **含图树洞默认下载图片**到 `<输出目录>/images/` 并**嵌入长图**正文下方（`--no-images` 可关闭）
- 网络异常自动重试；401 / 人工验证等错误给出明确提示
- 可只检查登录凭证是否有效

## 获取登录凭证

树洞没有公开 API，脚本复用你浏览器里的登录态，需要两个值：

1. **pku_token**：用浏览器打开并登录 <https://treehole.pku.edu.cn/web/>，
   按 `F12` 打开开发者工具：
   - 方式一：`Application（应用）` → `Cookies` → `https://treehole.pku.edu.cn` → 复制 `pku_token` 的值
   - 方式二：`Console` 里执行 `document.cookie`，从结果中找 `pku_token=...`
2. **pku-uuid**：开发者工具 `Application` → `Local Storage` → `https://treehole.pku.edu.cn`
   → 复制 `pku-uuid` 的**完整值**（形如 `Web_PKUHOLE_2.0.0_WEB_UUID_xxxxxxxx`）

`pku_token` 有效期约 2 天，过期后重新登录再复制一次即可。

### 凭证的三种配置方式（优先级从高到低）

1. 命令行参数：`--token "..." --uuid "..."`
2. 环境变量：`PKU_TOKEN`、`PKU_UUID`（可选 `PKU_COOKIE`）
3. 配置文件：复制 `config.example.json` 为 `config.json`，填入 `token` 与 `uuid`

> `--uuid` 建议与浏览器保持一致：登录时树洞会把设备标识写进登录流程，
> 不一致可能返回 401。不填时脚本会生成一个随机值并给出提示。

## 用法

```bash
# 检查凭证是否有效
python treehole_climber.py --check

# 抓取单个洞号（默认生成 output/12345.md、12345.json 和长图 12345.png）
python treehole_climber.py 12345

# 一次抓取多个洞号（支持 #洞号、洞链接）
python treehole_climber.py 12345 23456 '#23457' "https://treehole.pku.edu.cn/web/#/hole/34567"

# 输出到自定义目录（含图树洞默认下载图片到 dump/images/ 并嵌入长图）
python treehole_climber.py 12345 -o dump

# 不下载图片、不嵌入长图
python treehole_climber.py 12345 --no-images

# 不生成结果长图 / 不抓评论 / 不在终端打印正文
python treehole_climber.py 12345 --no-long-image
python treehole_climber.py 12345 --no-comments --quiet

# 指定凭证与请求间隔（秒）
python treehole_climber.py 12345 --token "eyJ..." --uuid "Web_PKUHOLE_2.0.0_WEB_UUID_xxxx" --delay 1.5
```

### 常用选项

| 选项 | 说明 |
| --- | --- |
| `-o, --output DIR` | 输出目录，默认 `./output` |
| `--no-long-image` | 不生成结果长图 `<洞号>.png`（默认生成） |
| `--no-comments` | 不抓取评论 |
| `--no-images` | 不下载含图树洞的图片，也不嵌入长图（默认下载到 `<输出目录>/images/` 并嵌入） |
| `--delay SEC` | 每次请求间隔秒数，默认 `1.0` |
| `--timeout SEC` | 单次请求超时，默认 `20` |
| `--retries N` | 网络异常 / 5xx 重试次数，默认 `3` |
| `--check` | 仅检查凭证是否有效 |
| `--quiet` | 不在终端打印 Markdown 正文 |
| `--token / --uuid / --cookie` | 直接传入凭证 |

## 输出示例

每次抓取默认在输出目录生成 3 个文件：`<洞号>.md`、`<洞号>.json`、`<洞号>.png`（结果长图）。

`<洞号>.png` 长图：宽 750px 的竖版卡片，依次展示洞号与时间/关注/回复、标签、正文、
全部评论（用户名、时间、cid、洞主徽章、引用回复）与页脚；支持自动换行与彩色 emoji。
每条评论的回复内容（引用框 + 正文）用该回复者的专属颜色圆角方框框出，用户名也使用同色系，
同一回复者在整张长图中颜色保持不变，便于跟踪对话。
含图树洞会把下载的图片按宽度自适应嵌入正文下方（透明图自动垫白底、圆角裁切、过高时等比缩小），
原图保存在 `<输出目录>/images/<洞号>.<扩展名>`；`--no-images` 可关闭下载与嵌入。
评论过多时最多展示 200 条（或高度达到安全上限）并附截断提示，完整内容始终在 md/json 中。
可用 `--no-long-image` 关闭。

`output/12345.md`：

```markdown
# 树洞 #12345

- 发布时间：2026-12-29 13:30:00
- 关注：12 ｜ 回复：34
- 标签：课程心得

---

正文内容……

## 评论（34）

### 1. Alice（洞主） · 2026-12-29 13:31:00 · cid=1001
评论正文……

### 2. Bob · 2026-12-29 13:32:00 · cid=1002
> 回复 Alice：被引用的内容
回复正文……
```

`output/12345.json` 保存接口原始字段（`hole` 与 `comments`），字段含义以接口实际返回为准。

## 常见问题

| 现象 | 原因与处理 |
| --- | --- |
| `HTTP 401` / 提示凭证无效 | `pku_token` 已过期或未填对；重新登录浏览器再复制。若只填了 token，检查 `pku-uuid` 是否与浏览器一致 |
| 提示需要人机/滑块/短信验证 | 账号被要求人工验证。先在浏览器打开树洞完成对应验证，再重试；确保 `--uuid` 与浏览器一致 |
| `网络请求失败` | 本机无法访问树洞，需处于校园网或连接北大 VPN |
| 提示洞不存在或已被删除 | 该洞确实已删除，或洞号写错 |
| 提示返回非 JSON | 可能被风控页面拦截，稍等片刻或先在浏览器完成验证 |
| 提示未安装 Pillow，长图跳过 | `pip install pillow` 后重试；md/json 不受影响 |
| 提示未找到可用的中文字体 | Windows/macOS 一般自带；Linux 可安装 `fonts-noto-cjk` |
| 含图树洞图片下载失败 | 图片可能已被删除或网络异常；长图中会注明，md/json 与评论不受影响，可稍后重试 |

## 接口说明（基于当前网页版实现）

- 基址：`https://treehole.pku.edu.cn/api`
- 鉴权：`Authorization: Bearer <pku_token>` + `Uuid: <pku-uuid>`（Cookie 同时携带 `pku_token`，如有 `XSRF-TOKEN` 则附带 `X-XSRF-TOKEN`）
- 单洞：`GET /pku_hole?pid=<洞号>`（返回 `data.data[0]`）
- 评论：`GET /pku_comment_v3/<洞号>?page=N&limit=15&sort=asc`（`data.data` + `data.last_page`）
- 图片：`GET /pku_image/<洞号>`

树洞网页版更新后接口可能变化，如遇接口整体不可用请对照浏览器开发者工具 Network 面板核对。

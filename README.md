# 卡带行情 · 多店比价

面向主机实体卡带/光盘玩家（NS / NS2 / PS4 / PS5）的多店实时比价与历史行情看板。整合 **6 家免登录安全回收商 + 1 家可选高危参考商**，内置 **小黑盒每日好价套利匹配**、**硬通货/逃生门/波幅量化分析**、**7 天保鲜架个人持仓** 与 **Apple Liquid Glass（液态玻璃）双主题界面**。

## 核心能力

- **6 家免登录安全回收商横向比价**：海螺电玩（自动拆解 **80% 到货预付 + 20% 售出尾款** 代售制）、老猎人电玩、火枪手电玩、杭州西子、不二家电玩、蘑菇时间，自动归并标题并汇总回收价 / 二手售价 / 全新价与库存明细。
- **高危商家自动避雷隔离**：百变兑（可选 Token `BAIBIANDUI_T`）因多起收卡后严重拖款案例，默认标记为 **高危避雷**，仅作行情摘录参考，**自动排除出最高回收推荐与套利计算**。
- **每日好价套利**：支持同步小黑盒每日好价帖，自动匹配本地安全买断最高回收价，扣除默认 ¥8 寄出邮费计算 7 天快出净利，高亮可倒赚与白玩微损机会。
- **股票级流动性与风险分析**：提供硬通货指数、逃生门宽窄（宽门秒退 / 窄门排队 / 高危锁死）、历史日级波幅与迷你 SVG Sparkline 走势线，支持一键切换原价 / 买断净损口径。
- **7 天保鲜架个人持仓**：记录在玩卡带买入价、运费与保本线，自动追踪当前买断总估值、浮盈亏与折价预警；在线模式持久化至 SQLite，离线快照模式回退浏览器 `localStorage`。
- **Apple Liquid Glass 双主题看板**：基于 iOS 26 / macOS 26 液态玻璃光学语言设计，支持深海曜石（Dark）与晨光冰晶（Light）双主题、流动漫射光场背景、对角镜面折射描边、光标微折射高光与响应式移动端适配。

## 已接入商家

| 商家 | 代码 | 需要 Token | 结算 / 历史特征 |
| :--- | :--- | :--- | :--- |
| 海螺电玩 | `hailuo` | 否（可选 `HAILUO_TOKEN`） | **代售制**（到货先打 80% + 售出结 20% 尾款），当日快照点 |
| 老猎人电玩 | `laolieren` | 否 | 二手/全新 SKU 实价 + **上游历史曲线** |
| 火枪手电玩 | `huoqiangshou` | 否 | 详情 + 回收估价问卷 + **上游历史曲线** |
| 杭州西子 | `hangzhouxizi` | 否 | 多规格官方回收实价 |
| 不二家电玩 | `buerjia` | 否 | 盒装/裸卡售价 + 本店/外部回收差价 |
| 蘑菇时间 | `mogushijian` | 否 | 全量目录本地 6h 缓存，纯官方回收实价 |
| 百变兑（高危避雷） | `baibiandui` | 是（`BAIBIANDUI_T`） | **高危避雷预警**：仅作行情参考，**自动排除出最高回收推荐** |

## 一键部署

### 1. 云平台 GitHub 直连部署（Muse / Zeabur / Railway / Render）

仓库已内置标准 `Dockerfile`、`Procfile` 与 `/health` 健康检查接口，开箱即用：

1. 将本仓库 Fork 或导入到 **Muse / Zeabur / Railway / Render** 等平台；
2. 平台会自动识别 `Dockerfile`（或 `Procfile`），并注入 `PORT` 环境变量；
3. 健康检查路径设置为 `/health`（返回 `{"status": "ok"}`）；
4. 如需重启后保留新增采集数据与个人持仓，请在平台持久化卷设置中将挂载路径指向 `/app/data`（仓库已预置 `data/prices.db` 与 `data/mogu_catalog_cache.json` 种子数据，首次启动即可直接浏览）。

### 2. Docker / Docker Compose 部署

```bash
# 使用 Docker Compose 一键启动（默认映射 18765 -> 8080，并挂载 ./data 持久化）
docker compose up -d --build

# 或直接使用 Docker 构建运行
docker build -t game-card-price .
docker run -d --name game-card-price -p 18765:8080 -v "$(pwd)/data:/app/data" game-card-price
```

启动后访问 `http://127.0.0.1:18765` 即可使用。

### 3. 本地 Python / Windows 启动

```bash
# 安装依赖
pip install -r requirements.txt

# 启动在线看板服务并自动打开浏览器（默认 127.0.0.1:18765，端口占用自动顺延）
python server.py --open
```

- **Windows 快捷启动**：直接双击 `启动看板.bat`。
- **离线快照秒开**：直接双击打开 `web/index.html`（需先通过 CLI 导出 `data/snapshot.js`）。

## 常用 CLI 命令

```bash
# 按关键词搜采全部 6 家免登录商家（温和限速 1.2~2.0s/次）
python collect.py --keyword 塞尔达 --platform NS --limit 10

# 指定商家子集或强制刷新蘑菇时间目录缓存
python collect.py --keyword 马里奥 --platform NS --merchants hailuo,laolieren,huoqiangshou --limit 8
python collect.py --keyword 塞尔达 --platform NS --refresh-cache

# 批量同步热销榜目录
python collect.py --hot --platform NS

# 同步小黑盒每日好价帖
python collect.py --deals

# 仅按最新归并规则重新归并（免重采）
python collect.py --remerge

# 仅重新导出离线快照（data/snapshot.json & data/snapshot.js）
python collect.py --export-only
```

## 环境变量

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `PORT` | `18765`（容器默认 `8080`） | 云托管标准端口；显式设置时严格绑定该端口，不再自动顺延 |
| `HOST` | `127.0.0.1`（容器默认 `0.0.0.0`） | 服务监听地址 |
| `CARD_PRICE_PORT` | `18765` | 本地运行首选端口（优先级低于 `PORT`） |
| `CARD_FALLBACK_PROXY` | 空 | 国内商家接口直连超时时使用的回退 HTTP 代理地址（如 `http://127.0.0.1:7890`） |
| `CARD_FALLBACK_PROXY_PORT` | `0`（禁用） | 可选本地回退代理探测端口；设为大于 `0` 的端口才会探测 |
| `HAILUO_TOKEN` | 空 | 可选，海螺电玩 Bearer Token |
| `BAIBIANDUI_T` | 空 | 可选，百变兑 Token（仅作高危避雷行情摘录，不参与推荐） |

## 免责与风险提示

- **行情参考口径**：各商家回收估价口径不同（官方实价 / 问卷推算 / 二手售价减差价），页面数据仅供个人比价参考，最终成交价以商家实际验货为准。
- **高危避雷提示**：百变兑已被标记为高危避雷商家并自动排除出最高回收推荐与套利排序，切勿轻易寄出高价值卡带。
- **温和限速声明**：采集器默认启用独立随机限速与直连会话（`session.trust_env = False`），请合理控制采集频率与并发，尊重各上游服务资源。

## License

本项目采用 [MIT License](LICENSE) 开源。

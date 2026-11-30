# 星衡 AdMatrix

**投放周会前，查清花费、追到原表，在同一个预算下比较下一轮方案。**

![星衡 AdMatrix 投放复盘工作台，展示合成投放周报](assets/workspace.webp)

[终期海报](docs/AI-星衡AdMatrix-终期海报.png) · [作品说明](docs/AI-星衡AdMatrix-作品说明.pdf) · [演示视频](video/AI-星衡AdMatrix-演示视频.mp4)

## 这样用

| 业务问题 | 工作台里的操作 |
| --- | --- |
| 这期钱花在哪里？ | 看各渠道消耗和成交披露。遇到缺失，先核对原表周期和行号。 |
| 哪笔素材费需要再核？ | 打开素材批次，确认它和主表费用的包含关系，再决定如何记录。 |
| 下轮预算怎么分？ | 填固定费和渠道上下限，对照不同分配方案，导出讨论稿。 |

![预算对比实拍，比较同一总额下的方案，合成样本](assets/budget.webp)

## 快速开始

[下载完整作品包](xintong-admatrix-final.zip)

克隆仓库或解压作品包后，在项目目录运行：

```sh
docker compose up --build
```

打开 http://127.0.0.1:8765。演示预载 12 条合成周报和 3 条素材，无需模型密钥。首次构建会获取基础镜像与依赖。停止时运行 `docker compose down`。也可以使用 Python 3.10+，安装 `requirements.txt` 后运行 `python3 scripts/start_demo.py`。前端已预构建。

## 问数、证据和复核经验

助手把自然语言转成查询计划，计算在本地完成，结果带有周期和来源行。查询成交缺失时，系统可随结果附上同一份底稿里已经复核的经验。更换底稿后重新按新数据计算。持续学习与策略自进化在独立合成沙箱内验证，保留版本比较与回退记录。

[运行与数据说明](docs/使用说明.md) · [模型接入](docs/模型接入.md) · [飞书只读接入](docs/飞书连接.md) · [策略实验](docs/策略实验.md)

## 开发与验证

- Python 依赖在 `requirements.txt`，后端测试运行 `python3 -m unittest discover -s tests -q`。
- 如需重建前端，使用 Node.js 20+，在 `web` 执行 `npm ci && npm run build`。
- 可以用 `python3 tests/http_review_notes_smoke.py -q` 复查经验回看。
- 发布包只带合成数据和可复验记录。依赖许可见 [第三方组件](THIRD_PARTY_NOTICES.md)。

维护者 xintong · tm047

# 星衡 AdMatrix

星衡把投放周报、素材和追投记录放在同一份工作底稿上。复盘时顺着来源核对金额和缺失字段，讨论下一轮预算时用同一总额比较分配方案。

[下载完整作品](./AI%E5%88%9B%E6%96%B0%E5%BA%94%E7%94%A8%E5%A4%A7%E8%B5%9B-tm047-%E6%98%9F%E8%A1%A1AdMatrix-%E5%AE%8C%E6%95%B4%E4%BD%9C%E5%93%81.zip) · [阅读作品说明](./AI%E5%88%9B%E6%96%B0%E5%BA%94%E7%94%A8%E5%A4%A7%E8%B5%9B-tm047-%E6%98%9F%E8%A1%A1AdMatrix-%E4%BD%9C%E5%93%81%E8%AF%B4%E6%98%8E.pdf) · [观看操作演示](./AI%E5%88%9B%E6%96%B0%E5%BA%94%E7%94%A8%E5%A4%A7%E8%B5%9B-tm047-%E6%98%9F%E8%A1%A1AdMatrix-%E6%BC%94%E7%A4%BA%E8%A7%86%E9%A2%91.mp4)

## 启动演示

解压完整作品包，进入 `星衡AdMatrix` 目录，运行 `docker compose up --build`。打开 [本地工作台](http://127.0.0.1:8765/) 即可查看合成周报和素材。也可以安装 `requirements.txt` 后运行 `python3 scripts/start_demo.py`。首次构建需要访问基础镜像仓库和 Python 包源。

尝试问「11 月 9 日至 15 日各工具花了多少钱」，再沿来源检查成交字段。到预算页设定总额、固定费用和上下限，就能并排比较历史份额、等额参考和人工方案。

Docker Hub 拉取受限时，可以提前从 Docker 官方镜像的 AWS ECR 副本取得基础镜像，再执行同一条 Compose 命令。

```sh
docker pull public.ecr.aws/docker/library/python:3.12-slim
docker tag public.ecr.aws/docker/library/python:3.12-slim python:3.12-slim
docker compose up --build
```

---
# 详细文档见https://modelscope.cn/docs/%E5%88%9B%E7%A9%BA%E9%97%B4%E5%8D%A1%E7%89%87
domain: #领域：cv/nlp/audio/multi-modal/AutoML
# - cv
tags: #自定义标签
-
datasets: #关联数据集
  evaluation:
  #- iic/ICDAR13_HCTR_Dataset
  test:
  #- iic/MTWI
  train:
  #- iic/SIBR
models: #关联模型
#- iic/ofa_ocr-recognition_general_base_zh

## 启动文件(若SDK为Gradio/Streamlit，默认为app.py, 若为Static HTML, 默认为index.html)
# deployspec:
#   entry_file: app.py
license: Apache License 2.0
---

# 二叉树与图的创建和遍历

上机6 作业程序：C 语言实现二叉树与图的创建、深度优先遍历、广度优先遍历，Python 提供网页服务，浏览器负责绘图与交互。

**在线访问**：<https://www.modelscope.cn/studios/LxzsHBYSXY/shangji6-tree-graph>
（无需注册登录，页面不要求填写任何密钥）

## 功能

- 二叉树：输入结点序列创建二叉搜索树，或上传机器生成/手绘图片识别任意二叉树。
- 图：输入顶点与边创建有向图/无向图，或上传图片识别图结构。
- 标签支持整数或单个英文字母；识别结果需人工确认后才遍历。
- C 核心负责建树、结构校验与遍历；网页只负责输入、绘图与展示。

## 运行

- 本地：双击 `一键运行.bat`，或 `python src\web_app.py`，访问 <http://127.0.0.1:8000>。
- 线上：容器监听 `0.0.0.0:7860`（魔搭创空间要求固定端口）；识别密钥由服务器端环境变量 `DEEPSEEK_API_KEY` 提供。

## 文件

- `src/01_原始程序_注释版.c`、`src/03_修正版.c`、`src/05_升级版.c`：C 核心三个阶段的版本。
- `src/web_app.py`：网页服务、C 库调用与识别接口。
- `src/index.html`：浏览器界面（树/图切换、SVG 绘图、识别候选编辑）。
- `docs/`：走程序与调试记录、错误清单、测试报告、升级说明、复杂度分析、完成形式与线上发布说明。
- `screenshots/`：调试与功能验证截图。
- `Dockerfile`：两阶段构建，运行镜像不含 GCC。

## 部署

线上部署在魔搭（ModelScope）创空间，使用 Docker。推送代码后需在空间设置页点「重新部署」才会生效。

## 克隆

```bash
git clone https://www.modelscope.cn/studios/LxzsHBYSXY/shangji6-tree-graph.git
```
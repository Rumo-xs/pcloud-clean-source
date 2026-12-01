# pcloud-clean-source

> 脱敏后的作品集源码副本 —— 原项目为个人云媒体多端平台。

## 这是什么

本仓库只保留可公开展示的核心源码，用于求职作品集与面试 Demo。原始项目是 Python 3.12 + Flask + Jinja2 + TypeScript + Flutter WebView 的多端媒体平台，集成 AI 刮削、多厂商机器翻译、FunASR/Whisper 语音识别、TTS、WebRTC GPU 推流与 WebGPU 超分等能力。

## 脱敏说明

- 已移除：业务数据与媒体库、模型权重、安装包、构建产物、虚拟环境、插件证据、会话记忆、二进制与媒体文件、git 历史。
- 已替换：密钥 / 口令 / 手机号 / 账号昵称 / 本机绝对路径 / 第三方临时签名 URL → 占位符。
- 已处理：不适内容所在行 → `[REDACTED: 不适内容已移除]`；领域术语中性化。
- 校验：密钥 / 手机号 / 绝对路径 / 弱口令 / 不适术语残留扫描 **0 命中**。

详细规则与复现脚本随求职材料单独交付。

## 目录

- `backend/` —— Flask 服务、AI 引擎、任务调度、WebRTC / 超分模块
- `frontend/web/` —— 运行时页面与脚本
- `frontend_src/` —— TypeScript 事实源与构建门禁
- `docs/`、`scripts/`、`build_tools/`、`mobile/SmediaMobile/lib/` —— 文档、脚本、打包工具、移动端壳

## 复现脱敏

见工具脚本 `tools/make_clean_source.py`（本仓库不包含该脚本，随求职材料单独交付）。

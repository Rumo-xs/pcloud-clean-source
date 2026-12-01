# pcloud

多端个人媒体中心：网页和手机都能访问，把自己书、视频、字幕和音频放在一处管理。

## 这个软件能做什么

- **看书和漫画**：导入小说 / 漫画，自动分章，记录看到哪里，下次打开接着读。
- **看视频和追剧**：管理本地视频，自动生成播放列表，支持轮播与进度书签。
- **字幕不折腾**：自动给视频找字幕，没找到的可以翻译，多语言统一在一个界面里切换。
- **听书**：把文字稿转成语音，或把音频转写成文字并自动校对，读完一章不用再逐句听。
- **整理媒体库**：把一堆乱命名的文件自动识别成"书名 / 作者 / 封面 / 简介"，省掉手工补录。
- **多端一致**：电脑浏览器和手机 App 都能用，手机在同一网络下自动找到服务，不用手输地址。
- **弱设备也能看高清**：把吃算力的画质增强放在电脑上算，手机只负责接收和播放，不发热。
- **自己掌控数据**：所有媒体、进度和配置都存在本地，不依赖外部服务。

## 目录导航

- `backend/` —— 服务端、阅读 / 视频 / 字幕 / 语音等能力模块
- `frontend/web/` —— 网页界面与脚本
- `frontend_src/` —— TypeScript 事实源与构建门禁
- `docs/` —— 架构说明与实测报告
- `scripts/`、`build_tools/` —— 启动脚本、打包与构建工具
- `mobile/SmediaMobile/lib/` —— 手机客户端

## 代码入口

- 媒体整理：`backend/core/core/guaxiao/smart_scraper.py`
- 语音转写：`backend/core/core/engine/asr_engine.py`
- AI 校对：`backend/api/mtxt/services/ai_proofread_service.py`
- 翻译接入：`backend/core/core/engine/translator_provider.py`
- 画质增强：`backend/superres_stream/`、`backend/webrtc_stream/`
